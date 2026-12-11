"""Publishing straight to YouTube, Instagram and TikTok (prompt 05, 5.1), through each platform's official API.

Nothing here downloads from those platforms: we only upload the user's own SEKT export to their own connected
account (YouTube Data API v3 videos.insert, Instagram API with Instagram Login REELS publishing, TikTok Content
Posting API Direct Post). A platform appears in the app only once its developer credentials are set (config.py).

What each needs before it works for the public (see PRODUCT.md, "Publishing"):
  - YouTube: an OAuth consent screen verified by Google for the youtube.upload scope; until the API project passes
    YouTube's audit, every upload is locked to private. Quota: 10,000 units a day, an upload costs 1,600 (~6 a day).
  - Instagram: a Meta app with App Review for instagram_business_content_publish; only professional (Business or
    Creator) accounts can publish; 100 API posts per account per 24 hours.
  - TikTok: an app with the Content Posting API (Direct Post); until TikTok audits it, posts can only be private
    (SELF_ONLY) and only for a handful of users.
Tokens are kept encrypted (crypto.encrypt) and are never sent to the browser.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

import httpx

from . import jobs
from .config import settings
from .crypto import decrypt, encrypt
from .store import EXPORTS, PUBLISH_ACCOUNTS, PUBLISH_POSTS, db, now_iso
from .storage import storage

log = logging.getLogger(__name__)
TIMEOUT = httpx.Timeout(60, connect=15)


class PublishError(RuntimeError):
    """Shown to the user as is (jobs.py lets `public` errors through), so keep it plain."""
    public = True


@dataclass
class Linked:
    external_id: str
    name: str
    tokens: dict


def redirect_uri(platform: str) -> str:
    return f"{settings.public_api.rstrip('/')}/api/publish/callback/{platform}"


def _check(r: httpx.Response, what: str) -> dict:
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 400 or (isinstance(data.get("error"), dict) and data["error"].get("code") not in (None, "ok")):
        log.warning("%s failed: %s %s", what, r.status_code, r.text[:500])
        raise PublishError(f"{what} failed ({r.status_code}). Try again, or reconnect the account.")
    return data


# ---------------------------------------------------------------- YouTube

class YouTube:
    id, label = "youtube", "YouTube"
    scopes = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"

    @staticmethod
    def enabled() -> bool:
        return bool(settings.youtube_client_id and settings.youtube_client_secret)

    @classmethod
    def authorize_url(cls, state: str) -> str:
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
            "client_id": settings.youtube_client_id, "redirect_uri": redirect_uri(cls.id), "response_type": "code",
            "scope": cls.scopes, "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true",
            "state": state})

    @classmethod
    def exchange(cls, code: str) -> Linked:
        t = _check(httpx.post("https://oauth2.googleapis.com/token", data={
            "code": code, "client_id": settings.youtube_client_id, "client_secret": settings.youtube_client_secret,
            "redirect_uri": redirect_uri(cls.id), "grant_type": "authorization_code"}, timeout=TIMEOUT), "Connecting YouTube")
        tokens = {"access_token": t["access_token"], "refresh_token": t.get("refresh_token", ""),
                  "expires_at": time.time() + int(t.get("expires_in", 3600))}
        me = _check(httpx.get("https://www.googleapis.com/youtube/v3/channels", params={"part": "snippet", "mine": "true"},
                              headers={"Authorization": f"Bearer {tokens['access_token']}"}, timeout=TIMEOUT),
                    "Reading your channel")
        items = me.get("items") or []
        if not items:
            raise PublishError("This Google account has no YouTube channel yet. Create one on YouTube, then connect.")
        return Linked(items[0]["id"], items[0]["snippet"].get("title", "YouTube channel"), tokens)

    @staticmethod
    def refresh(tokens: dict) -> dict:
        if tokens.get("expires_at", 0) > time.time() + 300:
            return tokens
        if not tokens.get("refresh_token"):
            raise PublishError("YouTube needs you to connect the account again.")
        t = _check(httpx.post("https://oauth2.googleapis.com/token", data={
            "client_id": settings.youtube_client_id, "client_secret": settings.youtube_client_secret,
            "refresh_token": tokens["refresh_token"], "grant_type": "refresh_token"}, timeout=TIMEOUT), "Renewing YouTube access")
        return {**tokens, "access_token": t["access_token"], "expires_at": time.time() + int(t.get("expires_in", 3600))}

    @staticmethod
    def upload(tokens: dict, account: dict, path: Path, post: dict, progress) -> dict:
        tags = [h.lstrip("#") for h in post.get("hashtags", [])][:30]
        desc = (post.get("description", "") + ("\n\n" + " ".join(post["hashtags"]) if post.get("hashtags") else "")).strip()
        meta = {"snippet": {"title": post["title"][:100], "description": desc[:5000], "tags": tags, "categoryId": "22"},
                "status": {"privacyStatus": post.get("privacy") or "public", "selfDeclaredMadeForKids": False,
                           "containsSyntheticMedia": False}}
        size = path.stat().st_size
        auth = {"Authorization": f"Bearer {tokens['access_token']}"}
        r = httpx.post("https://www.googleapis.com/upload/youtube/v3/videos",
                       params={"uploadType": "resumable", "part": "snippet,status"}, json=meta, timeout=TIMEOUT,
                       headers={**auth, "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)})
        _check(r, "Starting the YouTube upload")
        progress(0.2, "Uploading to YouTube")
        with open(path, "rb") as f:
            r = httpx.put(r.headers["Location"], content=f, timeout=httpx.Timeout(1800, connect=15),
                          headers={**auth, "Content-Type": "video/mp4", "Content-Length": str(size)})
        v = _check(r, "Uploading to YouTube")
        return {"post_id": v["id"], "url": f"https://youtu.be/{v['id']}",
                "note": "" if v.get("status", {}).get("privacyStatus") == "public" else "Posted as private."}


# ---------------------------------------------------------------- Instagram (Instagram API with Instagram Login)

IG = "https://graph.instagram.com/v21.0"


class Instagram:
    id, label = "instagram", "Instagram"

    @staticmethod
    def enabled() -> bool:
        return bool(settings.instagram_app_id and settings.instagram_app_secret)

    @classmethod
    def authorize_url(cls, state: str) -> str:
        return "https://www.instagram.com/oauth/authorize?" + urlencode({
            "client_id": settings.instagram_app_id, "redirect_uri": redirect_uri(cls.id), "response_type": "code",
            "scope": "instagram_business_basic,instagram_business_content_publish", "state": state})

    @classmethod
    def exchange(cls, code: str) -> Linked:
        short = _check(httpx.post("https://api.instagram.com/oauth/access_token", data={
            "client_id": settings.instagram_app_id, "client_secret": settings.instagram_app_secret,
            "grant_type": "authorization_code", "redirect_uri": redirect_uri(cls.id), "code": code}, timeout=TIMEOUT),
            "Connecting Instagram")
        long = _check(httpx.get("https://graph.instagram.com/access_token", params={
            "grant_type": "ig_exchange_token", "client_secret": settings.instagram_app_secret,
            "access_token": short["access_token"]}, timeout=TIMEOUT), "Connecting Instagram")
        tokens = {"access_token": long["access_token"], "expires_at": time.time() + int(long.get("expires_in", 5_184_000)),
                  "refreshed_at": time.time()}
        me = _check(httpx.get(f"{IG}/me", params={"fields": "user_id,username,account_type",
                                                   "access_token": tokens["access_token"]}, timeout=TIMEOUT),
                    "Reading your Instagram account")
        return Linked(str(me.get("user_id") or me.get("id")), "@" + me.get("username", "instagram"), tokens)

    @staticmethod
    def refresh(tokens: dict) -> dict:
        if time.time() - tokens.get("refreshed_at", 0) < 7 * 86400 and tokens.get("expires_at", 0) > time.time() + 86400:
            return tokens
        if tokens.get("expires_at", 0) < time.time():
            raise PublishError("Instagram needs you to connect the account again.")
        t = _check(httpx.get("https://graph.instagram.com/refresh_access_token", params={
            "grant_type": "ig_refresh_token", "access_token": tokens["access_token"]}, timeout=TIMEOUT), "Renewing Instagram access")
        return {"access_token": t["access_token"], "expires_at": time.time() + int(t.get("expires_in", 5_184_000)),
                "refreshed_at": time.time()}

    @staticmethod
    def upload(tokens: dict, account: dict, path: Path, post: dict, progress) -> dict:
        # Instagram fetches the video itself, from a short-lived signed link to the export
        e = db().get(EXPORTS, post["export_id"])
        video_url = storage.signed_get(e["key"], 3 * 3600, None, "video/mp4")
        caption = (post.get("title", "") + "\n\n" + post.get("description", "")).strip()
        if post.get("hashtags"):
            caption += "\n\n" + " ".join(post["hashtags"][:30])
        tok = tokens["access_token"]
        c = _check(httpx.post(f"{IG}/{account['external_id']}/media", data={
            "media_type": "REELS", "video_url": video_url, "caption": caption[:2200], "share_to_feed": "true",
            "access_token": tok}, timeout=TIMEOUT), "Sending the video to Instagram")
        cid = c["id"]
        for i in range(120):  # Instagram processes the video before it can be published (usually under a minute)
            s = _check(httpx.get(f"{IG}/{cid}", params={"fields": "status_code,status", "access_token": tok},
                                 timeout=TIMEOUT), "Checking Instagram")
            if s.get("status_code") == "FINISHED":
                break
            if s.get("status_code") in ("ERROR", "EXPIRED"):
                raise PublishError("Instagram couldn't process this video. Reels must be 3 s to 15 min, 9:16 works best.")
            progress(min(0.85, 0.2 + i * 0.01), "Instagram is processing the video")
            time.sleep(5)
        else:
            raise PublishError("Instagram took too long to process the video. Try again later.")
        p = _check(httpx.post(f"{IG}/{account['external_id']}/media_publish", data={
            "creation_id": cid, "access_token": tok}, timeout=TIMEOUT), "Publishing on Instagram")
        link = ""
        try:
            link = httpx.get(f"{IG}/{p['id']}", params={"fields": "permalink", "access_token": tok},
                             timeout=TIMEOUT).json().get("permalink", "")
        except Exception:  # noqa: BLE001 - the post is up; the link is a nicety
            pass
        return {"post_id": p["id"], "url": link, "note": ""}


# ---------------------------------------------------------------- TikTok (Content Posting API, Direct Post)

TT = "https://open.tiktokapis.com/v2"


class TikTok:
    id, label = "tiktok", "TikTok"

    @staticmethod
    def enabled() -> bool:
        return bool(settings.tiktok_client_key and settings.tiktok_client_secret)

    @classmethod
    def authorize_url(cls, state: str) -> str:
        return "https://www.tiktok.com/v2/auth/authorize/?" + urlencode({
            "client_key": settings.tiktok_client_key, "redirect_uri": redirect_uri(cls.id), "response_type": "code",
            "scope": "user.info.basic,video.publish", "state": state})

    @staticmethod
    def _token(data: dict, what: str) -> dict:
        t = _check(httpx.post(f"{TT}/oauth/token/", data={"client_key": settings.tiktok_client_key,
                                                           "client_secret": settings.tiktok_client_secret, **data},
                              headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=TIMEOUT), what)
        if not t.get("access_token"):
            raise PublishError(f"{what} failed. Try again.")
        return {"access_token": t["access_token"], "refresh_token": t.get("refresh_token", ""),
                "expires_at": time.time() + int(t.get("expires_in", 86400)), "open_id": t.get("open_id", "")}

    @classmethod
    def exchange(cls, code: str) -> Linked:
        tokens = cls._token({"code": code, "grant_type": "authorization_code", "redirect_uri": redirect_uri(cls.id)},
                            "Connecting TikTok")
        me = _check(httpx.get(f"{TT}/user/info/", params={"fields": "open_id,display_name"},
                              headers={"Authorization": f"Bearer {tokens['access_token']}"}, timeout=TIMEOUT),
                    "Reading your TikTok account")
        u = (me.get("data") or {}).get("user") or {}
        return Linked(u.get("open_id") or tokens["open_id"], u.get("display_name") or "TikTok account", tokens)

    @classmethod
    def refresh(cls, tokens: dict) -> dict:
        if tokens.get("expires_at", 0) > time.time() + 300:
            return tokens
        if not tokens.get("refresh_token"):
            raise PublishError("TikTok needs you to connect the account again.")
        return cls._token({"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]}, "Renewing TikTok access")

    @staticmethod
    def upload(tokens: dict, account: dict, path: Path, post: dict, progress) -> dict:
        auth = {"Authorization": f"Bearer {tokens['access_token']}", "Content-Type": "application/json; charset=UTF-8"}
        info = _check(httpx.post(f"{TT}/post/publish/creator_info/query/", headers=auth, timeout=TIMEOUT),
                      "Checking your TikTok account").get("data", {})
        options = info.get("privacy_level_options") or ["SELF_ONLY"]
        want = post.get("privacy") or ("PUBLIC_TO_EVERYONE" if settings.tiktok_audited else "SELF_ONLY")
        privacy = want if want in options else "SELF_ONLY"
        size = path.stat().st_size
        chunk = size if size <= 64 * 1024**2 else 10 * 1024**2
        count = max(1, size // chunk)
        title = (post.get("title", "") + " " + " ".join(post.get("hashtags", []))).strip()[:2200]
        init = _check(httpx.post(f"{TT}/post/publish/video/init/", headers=auth, timeout=TIMEOUT, json={
            "post_info": {"title": title, "privacy_level": privacy, "disable_comment": False, "disable_duet": False,
                          "disable_stitch": False, "is_aigc": False},
            "source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk,
                            "total_chunk_count": count}}), "Starting the TikTok upload")["data"]
        with open(path, "rb") as f:
            for i in range(count):
                start = i * chunk
                end = size if i == count - 1 else start + chunk  # the last chunk takes the remainder
                f.seek(start)
                body = f.read(end - start)
                _r = httpx.put(init["upload_url"], content=body, timeout=httpx.Timeout(600, connect=15), headers={
                    "Content-Type": "video/mp4", "Content-Length": str(len(body)),
                    "Content-Range": f"bytes {start}-{end - 1}/{size}"})
                if _r.status_code >= 400:
                    raise PublishError(f"Uploading to TikTok failed ({_r.status_code}). Try again.")
                progress(0.2 + 0.6 * (i + 1) / count, "Uploading to TikTok")
        for _ in range(120):
            st = _check(httpx.post(f"{TT}/post/publish/status/fetch/", headers=auth, timeout=TIMEOUT,
                                   json={"publish_id": init["publish_id"]}), "Checking TikTok").get("data", {})
            if st.get("status") == "PUBLISH_COMPLETE":
                break
            if st.get("status") == "FAILED":
                raise PublishError(f"TikTok turned the video down ({st.get('fail_reason', 'no reason given')}).")
            time.sleep(5)
        return {"post_id": init["publish_id"], "url": "",
                "note": "" if privacy != "SELF_ONLY" else "Posted as private (only you can see it) until TikTok approves SEKT."}


PROVIDERS = {p.id: p for p in (YouTube, Instagram, TikTok)}


def enabled() -> list[str]:
    return [k for k, p in PROVIDERS.items() if p.enabled()]


def save_tokens(account_id: str, tokens: dict) -> None:
    db().update(PUBLISH_ACCOUNTS, account_id, {"tokens": encrypt(json.dumps(tokens)), "updated_at": now_iso()})


def load_tokens(account: dict) -> dict:
    try:
        return json.loads(decrypt(account["tokens"]))
    except (ValueError, KeyError) as e:
        raise PublishError("Connect this account again.") from e


# ---------------------------------------------------------------- the worker job

@jobs.handler("publish")
def handle_publish(ctx: jobs.JobContext) -> dict:
    post = db().get(PUBLISH_POSTS, ctx.payload["post_id"])
    if not post or post["uid"] != ctx.uid or post["status"] == "canceled":
        return {"skipped": True}
    if post["status"] == "done":
        return {"done": True}
    acct = db().get(PUBLISH_ACCOUNTS, post["account_id"])
    if not acct or acct["uid"] != ctx.uid:
        raise PublishError("That account was disconnected, so the video wasn't posted.")
    prov = PROVIDERS[acct["platform"]]
    if not prov.enabled():
        raise PublishError(f"Posting to {prov.label} is switched off right now.")
    e = db().get(EXPORTS, post["export_id"])
    if not e or e.get("status") != "done" or not e.get("key") or not storage.exists(e["key"]):
        raise PublishError("The export was deleted or expired, so the video wasn't posted. Export it again.")
    db().update(PUBLISH_POSTS, post["id"], {"status": "uploading", "started_at": now_iso()})
    tokens = load_tokens(acct)
    fresh = prov.refresh(tokens)
    if fresh is not tokens:
        save_tokens(acct["id"], fresh)
    ctx.progress(0.1, f"Posting to {prov.label}", force=True)
    out = prov.upload(fresh, acct, storage.local_path(e["key"]), post, lambda f, m: ctx.progress(f, m))
    db().update(PUBLISH_POSTS, post["id"], {"status": "done", "finished_at": now_iso(), "external_id": out["post_id"],
                                            "url": out.get("url", ""), "note": out.get("note", ""), "error": ""})
    return {"platform": acct["platform"], "post": out["post_id"]}


def _publish_failed(job: dict, err: str) -> None:
    pid = job["payload"].get("post_id")
    p = db().get(PUBLISH_POSTS, pid) if pid else None
    if p and p["status"] not in ("done", "canceled"):
        db().update(PUBLISH_POSTS, pid, {"status": "canceled" if err == "canceled" else "failed",
                                         "error": "" if err == "canceled" else err, "finished_at": now_iso()})


jobs.FAIL_HOOKS["publish"] = _publish_failed
