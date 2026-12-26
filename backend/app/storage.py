"""Immutable object storage.

Local filesystem implementation of an S3-like put/get interface. Objects are content-addressed
(SHA-256) under a tenant prefix, so the same bytes are never overwritten with different content.
Swap `LocalObjectStore` for an S3 implementation in production; callers only use put/get/delete.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from .config import get_settings


class ObjectStore(Protocol):
    def put(self, key: str, data: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...
    def exists(self, key: str) -> bool: ...
    def list(self) -> Iterator[tuple[str, datetime]]: ...  # every key, and when it was stored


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

    def list(self) -> Iterator[tuple[str, datetime]]:
        for p in self.root.rglob("*"):
            if p.is_file():
                yield p.relative_to(self.root).as_posix(), datetime.fromtimestamp(p.stat().st_mtime, timezone.utc)


class S3ObjectStore:
    """S3 / S3-compatible store. Objects are encrypted server-side and never overwritten."""

    def __init__(self, bucket: str, prefix: str = "", region: str | None = None, endpoint_url: str | None = None,
                 kms_key_id: str | None = None, client=None):
        if client is None:
            import boto3

            client = boto3.client("s3", region_name=region, endpoint_url=endpoint_url)
        self.s3 = client
        self.bucket = bucket
        self.prefix = prefix.strip("/") + "/" if prefix.strip("/") else ""
        self.kms_key_id = kms_key_id

    def _key(self, key: str) -> str:
        if ".." in key.split("/") or key.startswith("/"):
            raise ValueError("invalid storage key")
        return self.prefix + key

    def put(self, key: str, data: bytes) -> None:
        if self.exists(key):
            return  # immutable: content-addressed keys never change
        enc = {"ServerSideEncryption": "aws:kms", "SSEKMSKeyId": self.kms_key_id} if self.kms_key_id else {"ServerSideEncryption": "AES256"}
        self.s3.put_object(Bucket=self.bucket, Key=self._key(key), Body=data, ChecksumAlgorithm="SHA256", **enc)

    def get(self, key: str) -> bytes:
        return self.s3.get_object(Bucket=self.bucket, Key=self._key(key))["Body"].read()

    def delete(self, key: str) -> None:
        self.s3.delete_object(Bucket=self.bucket, Key=self._key(key))

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.s3.head_object(Bucket=self.bucket, Key=self._key(key))
            return True
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return False
            raise

    def list(self) -> Iterator[tuple[str, datetime]]:
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=self.prefix):
            for o in page.get("Contents", []):
                yield o["Key"][len(self.prefix):], o["LastModified"]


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
        s = get_settings()
        if s.storage_backend == "s3":
            if not s.s3_bucket:
                raise RuntimeError("VIDHI_S3_BUCKET is required when VIDHI_STORAGE_BACKEND=s3")
            _store = S3ObjectStore(s.s3_bucket, s.s3_prefix, s.s3_region or None, s.s3_endpoint_url or None, s.s3_kms_key_id or None)
        else:
            _store = LocalObjectStore(s.storage_dir)
    return _store


def reset_store() -> None:
    global _store
    _store = None
