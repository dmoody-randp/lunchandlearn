"""Artifact storage backends: S3 (production) and a local directory mirror (--local)."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol


class Storage(Protocol):
    def put(self, key: str, body: bytes, content_type: str = "application/octet-stream") -> None: ...


class S3Storage:
    def __init__(self, bucket: str, client=None, region: str | None = None) -> None:
        import boto3

        self.bucket = bucket
        self.client = client or boto3.client("s3", region_name=region)

    def put(self, key: str, body: bytes, content_type: str = "application/octet-stream") -> None:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=body, ContentType=content_type)


class LocalStorage:
    """Writes objects under ``root`` using the same key layout as S3."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def put(self, key: str, body: bytes, content_type: str = "application/octet-stream") -> None:
        dest = self.root / key
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".tmp")
        tmp.write_bytes(body)
        tmp.replace(dest)
