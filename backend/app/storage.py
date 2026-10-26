"""Blob storage behind an interface. Local disk now; a GCS/S3 implementation slots in later.

Keys are relative, slash-separated paths such as "users/<uid>/assets/<aid>/proxy.mp4".
Workers need real files for ffmpeg, so `local_path` returns a path (a cloud backend would download to cache).
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import BinaryIO, Protocol

from .config import settings


class Storage(Protocol):
    def local_path(self, key: str) -> Path: ...
    def write_stream(self, key: str, stream: BinaryIO, max_bytes: int) -> int: ...
    def exists(self, key: str) -> bool: ...
    def size(self, key: str) -> int: ...
    def delete_prefix(self, prefix: str) -> None: ...
    def usage(self, prefix: str) -> int: ...


class TooLarge(Exception):
    pass


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self.root = (root / "blobs").resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if not p.is_relative_to(self.root):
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


storage: Storage = LocalStorage(settings.data_dir)


def asset_prefix(user_id: str, asset_id: str) -> str:
    return f"users/{user_id}/assets/{asset_id}"


def project_prefix(user_id: str, project_id: str) -> str:
    return f"users/{user_id}/projects/{project_id}"
