"""Media access via short-lived signed links, plus the local-only upload endpoint.

On Google Cloud the link redirects to a V4-signed Cloud Storage URL (the bytes never pass through our servers).
Locally the file is served directly.
"""
from __future__ import annotations

import re
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse

from .. import music, services
from ..plans import limits_for
from ..crypto import sign, verify
from ..store import ASSETS, EXPORTS, PROJECTS, USERS, VERSIONS, db
from ..storage import TooLarge, storage

router = APIRouter(tags=["media"])
KINDS = {
    "athumb": (ASSETS, lambda d: services.thumb_key(d), "image/jpeg", False),
    "aproxy": (ASSETS, lambda d: services.proxy_key(d), "video/mp4", False),
    "vprev": (VERSIONS, lambda d: d.get("preview_key", ""), "video/mp4", False),
    "vposter": (VERSIONS, lambda d: (d.get("preview_key") or "").replace(".mp4", ".jpg"), "image/jpeg", False),
    "xwatch": (EXPORTS, lambda d: d.get("key", ""), "video/mp4", False),
    "xfile": (EXPORTS, lambda d: d.get("key", ""), "video/mp4", True),
    "xthumb": (EXPORTS, lambda d: d.get("thumb_key", ""), "image/jpeg", False),
    "blogo": (USERS, lambda d: f"users/{d['id']}/brand/logo.png" if (d.get("brand") or {}).get("logo_at") else "",
              "image/png", False),
}


def _download_name(e: dict) -> str:
    p = db().get(PROJECTS, e["project_id"]) or {}
    stem = re.sub(r"[^\w\-]+", "-", p.get("name", "video")).strip("-")[:60] or "video"
    return f"SEKT-{stem}-v{e['version']}-{e['preset']}.mp4"


@router.get("/api/m/{kind}/{doc_id}")
def media(kind: str, doc_id: str, u: str, exp: str, sig: str):
    if kind not in KINDS or not exp.isdigit() or int(exp) < time.time() or not verify(sig, kind, doc_id, u, exp):
        raise HTTPException(403, "This link has expired. Reload the page.")
    coll, key_fn, ctype, download = KINDS[kind]
    d = db().get(coll, doc_id)
    if not d or d.get("uid", d.get("id") if coll == USERS else None) != u:
        raise HTTPException(404, "Not found")
    key = key_fn(d)
    if not key or not storage.exists(key):
        raise HTTPException(404, "Not ready yet")
    name = _download_name(d) if download else None
    if storage.direct_upload:  # GCS: hand the browser a signed URL
        return RedirectResponse(storage.signed_get(key, 3600, name, ctype), status_code=302,
                                headers={"Cache-Control": "private, max-age=1800"})
    return FileResponse(storage.local_path(key), media_type=ctype, filename=name,
                        content_disposition_type="attachment" if download else "inline",
                        headers={"Cache-Control": "private, max-age=1800"})


@router.get("/api/music/{track_id}")
def music_file(track_id: str):
    path = music.path_for(track_id)
    if not path:
        raise HTTPException(404, "No such track")
    ctype = "audio/mpeg" if path.suffix == ".mp3" else "audio/wav"
    return FileResponse(path, media_type=ctype, headers={"Cache-Control": "public, max-age=86400"})


def local_upload_url(asset_id: str, uid: str) -> str:
    exp = str(int(time.time()) + 3600)
    return f"/api/upload/{asset_id}?u={uid}&exp={exp}&sig={sign('upload', asset_id, uid, exp)}"


@router.put("/api/upload/{asset_id}")
async def local_upload(asset_id: str, u: str, exp: str, sig: str, request: Request) -> dict:
    """Local development stand-in for a signed Cloud Storage upload URL."""
    if storage.direct_upload:
        raise HTTPException(404, "Not found")
    if not exp.isdigit() or int(exp) < time.time() or not verify(sig, "upload", asset_id, u, exp):
        raise HTTPException(403, "Upload link expired")
    a = db().get(ASSETS, asset_id)
    if not a or a["uid"] != u or a.get("status") != "uploading":
        raise HTTPException(404, "Not found")
    max_bytes = limits_for(db().get(USERS, u)).max_upload_bytes
    dest = storage.local_path(a["original_key"])
    tmp = dest.with_suffix(dest.suffix + ".part")
    total = 0
    try:
        with open(tmp, "wb") as f:
            async for chunk in request.stream():
                total += len(chunk)
                if total > max_bytes:
                    raise TooLarge()
                f.write(chunk)
        tmp.replace(dest)
    except TooLarge:
        raise HTTPException(413, f"File too large (max {max_bytes // 1024**2} MB)")
    finally:
        tmp.unlink(missing_ok=True)
    return {"ok": True, "bytes": total}
