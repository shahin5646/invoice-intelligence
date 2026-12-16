"""Object storage protocol, LocalStorage fallback, and S3-compatible implementation."""

from collections.abc import Iterator
from pathlib import Path
from typing import Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


class ObjectStorage(Protocol):
    def exists(self, key: str) -> bool: ...
    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None: ...
    def get_bytes(self, key: str) -> bytes: ...
    def iter_chunks(self, key: str, chunk_size: int = 65536) -> Iterator[bytes]: ...
    def presign_put(
        self,
        key: str,
        content_type: str = "application/octet-stream",
        expires_s: int = 900,
        content_length: int | None = None,
    ) -> str: ...
    def presign_get(self, key: str, expires_s: int = 300) -> str: ...
    def delete_object(self, key: str) -> None: ...


class LocalStorage:
    """Deterministic local directory storage keyed by object key (tests/dev fallback)."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        target = (self.root / key).resolve()
        if not target.is_relative_to(self.root.resolve()):
            raise ValueError(f"Invalid storage key: {key}")
        return target

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def get_bytes(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise FileNotFoundError(key)
        return path.read_bytes()

    def iter_chunks(self, key: str, chunk_size: int = 65536) -> Iterator[bytes]:
        path = self._path(key)
        if not path.is_file():
            raise FileNotFoundError(key)
        with path.open("rb") as fh:
            while chunk := fh.read(chunk_size):
                yield chunk

    def presign_put(
        self,
        key: str,
        content_type: str = "application/octet-stream",
        expires_s: int = 900,
        content_length: int | None = None,
    ) -> str:
        if content_length is not None and content_length <= 0:
            raise ValueError("content_length must be positive")
        self._path(key)
        return f"local://put/{key}"

    def presign_get(self, key: str, expires_s: int = 300) -> str:
        self._path(key)
        return f"local://get/{key}"

    def delete_object(self, key: str) -> None:
        path = self._path(key)
        path.unlink(missing_ok=True)


class S3Storage:
    """S3-compatible storage with separate internal (server) and public (browser presign) endpoints."""

    def __init__(
        self,
        *,
        endpoint_url: str,
        public_endpoint_url: str,
        bucket: str,
        access_key: str,
        secret_key: str,
        region: str = "us-east-1",
    ) -> None:
        self.bucket = bucket
        self.region = region
        cfg = Config(signature_version="s3v4", s3={"addressing_style": "path"})
        common = {
            "aws_access_key_id": access_key,
            "aws_secret_access_key": secret_key,
            "region_name": region,
            "config": cfg,
        }
        self._internal = boto3.client("s3", endpoint_url=endpoint_url, **common)
        self._public = boto3.client(
            "s3", endpoint_url=public_endpoint_url or endpoint_url, **common
        )

    def ensure_bucket(self) -> None:
        """Create the configured bucket if missing; safe to call repeatedly."""
        try:
            self._internal.head_bucket(Bucket=self.bucket)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"404", "NoSuchBucket", "NotFound"}:
                self._internal.create_bucket(Bucket=self.bucket)
            else:
                raise

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        self._internal.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    def get_bytes(self, key: str) -> bytes:
        try:
            resp = self._internal.get_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in {"NoSuchKey", "404"}:
                raise FileNotFoundError(key) from exc
            raise
        return resp["Body"].read()

    def exists(self, key: str) -> bool:
        try:
            self._internal.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in {"NoSuchKey", "404", "NotFound"}:
                return False
            raise

    def iter_chunks(self, key: str, chunk_size: int = 65536) -> Iterator[bytes]:
        try:
            resp = self._internal.get_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in {"NoSuchKey", "404"}:
                raise FileNotFoundError(key) from exc
            raise
        body = resp["Body"]
        try:
            yield from body.iter_chunks(chunk_size=chunk_size)
        finally:
            body.close()

    def presign_put(
        self,
        key: str,
        content_type: str = "application/octet-stream",
        expires_s: int = 900,
        content_length: int | None = None,
    ) -> str:
        params: dict[str, str | int] = {
            "Bucket": self.bucket,
            "Key": key,
            "ContentType": content_type,
        }
        if content_length is not None:
            if content_length <= 0:
                raise ValueError("content_length must be positive")
            params["ContentLength"] = content_length
        return self._public.generate_presigned_url(
            "put_object",
            Params=params,
            ExpiresIn=expires_s,
        )

    def presign_get(self, key: str, expires_s: int = 300) -> str:
        return self._public.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=expires_s,
        )

    def delete_object(self, key: str) -> None:
        self._internal.delete_object(Bucket=self.bucket, Key=key)


def build_storage(settings) -> ObjectStorage:
    """Build S3Storage when `s3_endpoint_url` is configured, else LocalStorage."""
    if settings.s3_endpoint_url:
        return S3Storage(
            endpoint_url=settings.s3_endpoint_url,
            public_endpoint_url=settings.s3_public_endpoint_url or settings.s3_endpoint_url,
            bucket=settings.s3_bucket,
            access_key=settings.s3_access_key,
            secret_key=settings.s3_secret_key,
            region=settings.s3_region,
        )
    return LocalStorage(Path(settings.storage_root))


def main() -> None:
    """Idempotently create the configured S3 bucket."""
    from app.core.config import load

    cfg = load()
    if not cfg.s3_endpoint_url:
        raise RuntimeError("S3_ENDPOINT_URL is not set")
    storage = S3Storage(
        endpoint_url=cfg.s3_endpoint_url,
        public_endpoint_url=cfg.s3_public_endpoint_url or cfg.s3_endpoint_url,
        bucket=cfg.s3_bucket,
        access_key=cfg.s3_access_key,
        secret_key=cfg.s3_secret_key,
        region=cfg.s3_region,
    )
    storage.ensure_bucket()


if __name__ == "__main__":
    main()
