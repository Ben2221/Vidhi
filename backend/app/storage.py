"""Immutable object storage.

Local filesystem implementation of an S3-like put/get interface. Objects are content-addressed
(SHA-256) under a tenant prefix, so the same bytes are never overwritten with different content.
Swap `LocalObjectStore` for an S3 implementation in production; callers only use put/get/delete.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Protocol

from .config import get_settings


class ObjectStore(Protocol):
    def put(self, key: str, data: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...
    def exists(self, key: str) -> bool: ...


class LocalObjectStore:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root not in p.parents:
            raise ValueError("invalid storage key")
        return p

    def put(self, key: str, data: bytes) -> None:
        p = self._path(key)
        if p.exists():
            return  # immutable: content-addressed keys never change
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(p)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        return self._path(key).exists()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tenant_key(tenant_id: str, sha256: str, ext: str) -> str:
    return f"tenants/{tenant_id}/originals/{sha256[:2]}/{sha256}{ext}"


def corpus_key(sha256: str, ext: str) -> str:
    return f"corpus/originals/{sha256[:2]}/{sha256}{ext}"


_store: ObjectStore | None = None


def get_store() -> ObjectStore:
    global _store
    if _store is None:
        _store = LocalObjectStore(get_settings().storage_dir)
    return _store


def reset_store() -> None:
    global _store
    _store = None
