"""Object storage with compare-and-swap writes: S3 on AWS, a directory for local use."""

from __future__ import annotations

import hashlib
import os
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, NamedTuple, Protocol
from urllib.parse import urlparse
from urllib.request import url2pathname


class StoredObject(NamedTuple):
    body: bytes
    etag: str


class PreconditionFailed(RuntimeError):
    """Someone else wrote the object first."""


class ObjectStore(Protocol):
    def get(self, key: str) -> StoredObject | None: ...

    def put(self, key: str, body: bytes, *, if_match: str | None = None, if_absent: bool = False) -> str:
        """Write and return the new etag. Raises PreconditionFailed when a condition does not hold."""
        ...

    def delete(self, key: str) -> None: ...

    def list(self, prefix: str) -> list[str]: ...


def open_store(url: str) -> ObjectStore:
    parsed = urlparse(url)
    if parsed.scheme == "s3":
        return S3Store(parsed.netloc, parsed.path.strip("/"))
    if parsed.scheme == "file":
        return LocalStore(Path(url2pathname(parsed.path)))
    raise ValueError(f"Unsupported object store {url!r}. Use file:///path or s3://bucket/prefix")


class S3Store:
    def __init__(self, bucket: str, prefix: str = "", client: Any = None) -> None:
        import boto3
        from botocore.config import Config

        self._bucket = bucket
        self._prefix = f"{prefix}/" if prefix else ""
        # botocore retries with exponential backoff and jitter; no second retry layer is added.
        self._client = client or boto3.client(
            "s3",
            config=Config(retries={"mode": "standard", "max_attempts": 6}, connect_timeout=5, read_timeout=60),
        )

    def get(self, key: str) -> StoredObject | None:
        from botocore.exceptions import ClientError

        try:
            response = self._client.get_object(Bucket=self._bucket, Key=self._prefix + key)
        except ClientError as error:
            if error.response["Error"]["Code"] in ("NoSuchKey", "404"):
                return None
            raise
        return StoredObject(response["Body"].read(), response["ETag"])

    def put(self, key: str, body: bytes, *, if_match: str | None = None, if_absent: bool = False) -> str:
        from botocore.exceptions import ClientError

        conditions: dict[str, str] = {}
        if if_match is not None:
            conditions["IfMatch"] = if_match
        if if_absent:
            conditions["IfNoneMatch"] = "*"
        try:
            response = self._client.put_object(Bucket=self._bucket, Key=self._prefix + key, Body=body, **conditions)
        except ClientError as error:
            # 409 is a concurrent conditional write; 404 is If-Match on an object that is gone.
            status = error.response["ResponseMetadata"]["HTTPStatusCode"]
            if conditions and status in (404, 409, 412):
                raise PreconditionFailed(key) from error
            raise
        etag: str = response["ETag"]
        return etag

    def delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=self._prefix + key)

    def list(self, prefix: str) -> list[str]:
        pages = self._client.get_paginator("list_objects_v2").paginate(
            Bucket=self._bucket, Prefix=self._prefix + prefix
        )
        return sorted(item["Key"][len(self._prefix) :] for page in pages for item in page.get("Contents", []))


class LocalStore:
    """Same semantics on a local directory. Safe across processes on one machine."""

    _STALE_LOCK_S = 30.0

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    def get(self, key: str) -> StoredObject | None:
        try:
            body = self._path(key).read_bytes()
        except FileNotFoundError:
            return None
        return StoredObject(body, self._etag(body))

    def put(self, key: str, body: bytes, *, if_match: str | None = None, if_absent: bool = False) -> str:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._exclusive(path):
            if if_absent and path.exists():
                raise PreconditionFailed(key)
            if if_match is not None:
                current = self.get(key)
                if current is None or current.etag != if_match:
                    raise PreconditionFailed(key)
            temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
            temporary.write_bytes(body)
            os.replace(temporary, path)
        return self._etag(body)

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def list(self, prefix: str) -> list[str]:
        keys = (p.relative_to(self._root).as_posix() for p in self._root.rglob("*") if p.is_file())
        return sorted(key for key in keys if key.startswith(prefix) and not key.rsplit("/", 1)[-1].startswith("."))

    def _path(self, key: str) -> Path:
        path = (self._root / key).resolve()
        if not path.is_relative_to(self._root):
            raise ValueError(f"Key escapes the store: {key!r}")
        return path

    @staticmethod
    def _etag(body: bytes) -> str:
        return hashlib.sha256(body).hexdigest()

    @contextmanager
    def _exclusive(self, path: Path) -> Iterator[None]:
        # O_EXCL works on Windows, macOS and Linux, unlike fcntl.
        lock = path.with_name(f".{path.name}.lock")
        deadline = time.monotonic() + self._STALE_LOCK_S
        while True:
            try:
                os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                break
            except (FileExistsError, PermissionError):
                if time.monotonic() > deadline:
                    lock.unlink(missing_ok=True)
                    deadline = time.monotonic() + self._STALE_LOCK_S
                time.sleep(0.02)
        try:
            yield
        finally:
            lock.unlink(missing_ok=True)
