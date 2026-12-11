"""Blob storage behind one interface.

Keys are relative, slash-separated paths, e.g. "users/<uid>/assets/<aid>/proxy.mp4".
- LocalStorage: files under data/blobs.
- GCSStorage: the bucket is mounted into the container with Cloud Storage FUSE (so ffmpeg reads/writes plain
  paths); browsers upload/download directly via short-lived V4 signed URLs, signed through the IAM API (no keys).
"""
from __future__ import annotations

import datetime as dt
import shutil
import threading
import time
from pathlib import Path
from typing import BinaryIO, Protocol

from .config import settings


class TooLarge(Exception):
    pass


class Storage(Protocol):
    direct_upload: bool

    def local_path(self, key: str) -> Path: ...
    def write_stream(self, key: str, stream: BinaryIO, max_bytes: int) -> int: ...
    def exists(self, key: str) -> bool: ...
    def copy(self, src: str, dst: str) -> bool: ...
    def size(self, key: str) -> int: ...
    def delete_prefix(self, prefix: str) -> None: ...
    def usage(self, prefix: str) -> int: ...
    def list_sizes(self, prefix: str) -> list[tuple[str, int]]: ...
    def signed_get(self, key: str, ttl: int, download_name: str | None = None, content_type: str | None = None) -> str: ...
    def signed_put(self, key: str, content_type: str, ttl: int = 3600, max_bytes: int = 0) -> str: ...
    def resumable_session(self, key: str, content_type: str, size: int, origin: str | None) -> str | None: ...


class LocalStorage:
    direct_upload = False

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if p != self.root and not p.is_relative_to(self.root):
            raise ValueError("bad storage key")
        return p

    def local_path(self, key: str) -> Path:
        p = self._resolve(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def write_stream(self, key: str, stream: BinaryIO, max_bytes: int) -> int:
        dest = self.local_path(key)
        tmp = dest.with_suffix(dest.suffix + ".part")
        total = 0
        try:
            with open(tmp, "wb") as f:
                while chunk := stream.read(1024 * 1024):
                    total += len(chunk)
                    if total > max_bytes:
                        raise TooLarge()
                    f.write(chunk)
            tmp.replace(dest)
        finally:
            tmp.unlink(missing_ok=True)
        return total

    def exists(self, key: str) -> bool:
        return bool(key) and self._resolve(key).exists()

    def copy(self, src: str, dst: str) -> bool:
        """Copy one file. False when the source doesn't exist."""
        s = self._resolve(src)
        if not s.is_file():
            return False
        shutil.copyfile(s, self.local_path(dst))
        return True

    def size(self, key: str) -> int:
        p = self._resolve(key)
        return p.stat().st_size if p.exists() else 0

    def delete_prefix(self, prefix: str) -> None:
        p = self._resolve(prefix)
        if p == self.root:
            raise ValueError("refusing to delete storage root")
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        elif p.exists():
            p.unlink()

    def usage(self, prefix: str) -> int:
        p = self._resolve(prefix)
        if not p.exists():
            return 0
        return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())

    def list_sizes(self, prefix: str) -> list[tuple[str, int]]:
        """(key, bytes) for every file under a prefix, for storage breakdowns."""
        p = self._resolve(prefix)
        if not p.is_dir():
            return []
        return [(f.relative_to(self.root).as_posix(), f.stat().st_size) for f in p.rglob("*") if f.is_file()]

    def signed_get(self, key: str, ttl: int, download_name: str | None = None, content_type: str | None = None) -> str:
        raise NotImplementedError  # local files are served by the media endpoint directly

    def signed_put(self, key: str, content_type: str, ttl: int = 3600, max_bytes: int = 0) -> str:
        raise NotImplementedError

    def resumable_session(self, key: str, content_type: str, size: int, origin: str | None) -> str | None:
        return None  # local uploads are one PUT to the API


class GCSStorage(LocalStorage):
    """Paths go through the FUSE mount; listing, deletes and signed URLs go through the GCS API."""
    direct_upload = True

    def __init__(self, bucket: str, mount: Path) -> None:
        from google.cloud import storage as gcs

        super().__init__(mount)
        self.client = gcs.Client(project=settings.gcp_project)
        self.bucket = self.client.bucket(bucket)
        self._sign_lock = threading.Lock()
        self._creds = None
        self._url_cache: dict[tuple, tuple[float, str]] = {}

    def local_path(self, key: str) -> Path:
        # FUSE creates parent "directories" implicitly; mkdir is harmless
        return super().local_path(key)

    def delete_prefix(self, prefix: str) -> None:
        if not prefix.strip("/"):
            raise ValueError("refusing to delete bucket root")
        blobs = list(self.client.list_blobs(self.bucket, prefix=prefix.rstrip("/") + "/"))
        single = self.bucket.blob(prefix)
        if not prefix.endswith("/") and single.exists():
            blobs.append(single)
        blobs = list({b.name: b for b in blobs}.values())  # the same object twice in one batch is a 404
        for i in range(0, len(blobs), 100):
            with self.client.batch(raise_exception=False):  # already gone (another worker, a lifecycle rule) is fine
                for b in blobs[i:i + 100]:
                    b.delete()

    def copy(self, src: str, dst: str) -> bool:
        """Server-side copy (no download through the mount)."""
        blob = self.bucket.blob(src)
        if not blob.exists():
            return False
        self.bucket.copy_blob(blob, self.bucket, dst)
        return True

    def usage(self, prefix: str) -> int:
        return sum(b.size or 0 for b in self.client.list_blobs(self.bucket, prefix=prefix.rstrip("/") + "/"))

    def list_sizes(self, prefix: str) -> list[tuple[str, int]]:
        return [(b.name, b.size or 0) for b in self.client.list_blobs(self.bucket, prefix=prefix.rstrip("/") + "/")]

    def _signing_kwargs(self) -> dict:
        import google.auth
        from google.auth.transport.requests import Request

        with self._sign_lock:
            if self._creds is None:
                self._creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
            if not self._creds.valid:
                self._creds.refresh(Request())
            email = settings.service_account or getattr(self._creds, "service_account_email", None)
            return {"service_account_email": email, "access_token": self._creds.token}

    def signed_get(self, key: str, ttl: int, download_name: str | None = None, content_type: str | None = None) -> str:
        cache_key = (key, download_name)
        hit = self._url_cache.get(cache_key)
        if hit and hit[0] > time.time() + 300:
            return hit[1]
        kwargs = self._signing_kwargs()
        disp = f'attachment; filename="{download_name}"' if download_name else None
        url = self.bucket.blob(key).generate_signed_url(
            version="v4", expiration=dt.timedelta(seconds=ttl), method="GET", response_disposition=disp,
            response_type=content_type, **kwargs)
        self._url_cache[cache_key] = (time.time() + ttl, url)
        return url

    def signed_put(self, key: str, content_type: str, ttl: int = 3600, max_bytes: int = 0) -> str:
        # The size range is part of the signature, so Cloud Storage itself refuses a bigger body. Without it the
        # URL accepted any size for an hour, and an upload that's never "completed" was only cleaned up days later.
        headers = {"x-goog-content-length-range": f"0,{max_bytes}"} if max_bytes else None
        return self.bucket.blob(key).generate_signed_url(
            version="v4", expiration=dt.timedelta(seconds=ttl), method="PUT", content_type=content_type,
            headers=headers, **self._signing_kwargs())

    def resumable_session(self, key: str, content_type: str, size: int, origin: str | None) -> str | None:
        """A resumable upload session: the client sends the file in chunks and, after a dropped connection (a phone
        locking, Wi-Fi to mobile data), asks how much arrived and carries on. Cloud Storage holds the session to the
        declared size, so nothing bigger can land. The origin is needed for browser CORS on the chunk requests."""
        return self.bucket.blob(key).create_resumable_upload_session(
            content_type=content_type, size=size, origin=origin, timeout=30)


storage: Storage = (GCSStorage(settings.bucket, Path(settings.media_mount)) if settings.backend == "gcp"
                    else LocalStorage(settings.data_dir / "blobs"))


def asset_prefix(uid: str, asset_id: str) -> str:
    return f"users/{uid}/assets/{asset_id}"


ORIGINAL_PREFIXES = ("originals", "originals-30d")  # bucket lifecycle rules delete these after 7 and 30 days
# chunks of long exports, kept so a re-export only renders what changed (render/chunks.py). Not counted as the user's
# storage; a bucket lifecycle rule deletes them after 7 days, and deleting a project or account deletes them at once
CACHE_PREFIX = "render-cache"


def chunk_prefix(uid: str, project_id: str) -> str:
    return f"{CACHE_PREFIX}/{uid}/{project_id}"


# Extensions an upload may keep on disk. Anything else is stored as .bin: ffmpeg picks some demuxers by extension
# (an ".m3u8" playlist would make it open other files and URLs), so the name must never choose one.
MEDIA_EXTS = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".mts", ".m2ts", ".3gp", ".mp3", ".wav", ".m4a",
              ".aac", ".flac", ".ogg", ".oga", ".opus", ".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".gif"}


def original_key(uid: str, asset_id: str, ext: str, retention_days: int = 7) -> str:
    """Originals live under a prefix per retention period so bucket lifecycle rules can expire them."""
    safe = ext.lower() if ext.lower() in MEDIA_EXTS else ".bin"
    prefix = "originals-30d" if retention_days >= 30 else "originals"
    return f"{prefix}/{uid}/{asset_id}{safe}"


def project_prefix(uid: str, project_id: str) -> str:
    return f"users/{uid}/projects/{project_id}"
