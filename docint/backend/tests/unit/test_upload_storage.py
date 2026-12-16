"""Unit tests for S3Storage public presign endpoint, path-style, streaming SHA-256, and API isolation."""

import ast
import hashlib
from pathlib import Path
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlparse

import pytest
from botocore.exceptions import ClientError

from app.api.routes_documents import _stream_sha256_and_size
from app.storage import LocalStorage, S3Storage


def test_upload_s3_presign_uses_public_endpoint_host():
    storage = S3Storage(
        endpoint_url="http://seaweedfs:8333",
        public_endpoint_url="http://localhost:8333",
        bucket="docint",
        access_key="docintadmin",
        secret_key="docintadmin",
    )
    put_url = storage.presign_put("t1/d1/invoice.pdf", content_type="application/pdf")
    get_url = storage.presign_get("t1/d1/invoice.pdf")
    assert urlparse(put_url).netloc == "localhost:8333"
    assert urlparse(get_url).netloc == "localhost:8333"
    assert "/docint/t1/d1/invoice.pdf" in urlparse(put_url).path


def test_upload_s3_presign_is_path_style():
    storage = S3Storage(
        endpoint_url="http://seaweedfs:8333",
        public_endpoint_url="http://localhost:8333",
        bucket="docint",
        access_key="docintadmin",
        secret_key="docintadmin",
        region="us-east-1",
    )
    assert storage._internal.meta.region_name == "us-east-1"
    assert storage._public.meta.region_name == "us-east-1"
    assert storage._internal.meta.config.s3["addressing_style"] == "path"
    assert storage._public.meta.config.s3["addressing_style"] == "path"

    put_url = storage.presign_put("t1/d1/invoice.pdf", content_type="application/pdf")
    parsed = urlparse(put_url)
    assert parsed.hostname == "localhost"
    assert parsed.path == "/docint/t1/d1/invoice.pdf"


def test_upload_s3_presign_signs_content_length(tmp_path):
    storage = S3Storage(
        endpoint_url="http://seaweedfs:8333",
        public_endpoint_url="http://localhost:8333",
        bucket="docint",
        access_key="docintadmin",
        secret_key="docintadmin",
    )
    put_url = storage.presign_put(
        "t1/d1/invoice.pdf", content_type="application/pdf", content_length=1234
    )
    signed_headers = parse_qs(urlparse(put_url).query).get("X-Amz-SignedHeaders", [""])[0]
    assert "content-length" in signed_headers.split(";")

    with pytest.raises(ValueError, match="positive"):
        storage.presign_put("t1/d1/invoice.pdf", content_length=0)

    local = LocalStorage(tmp_path)
    with pytest.raises(ValueError, match="positive"):
        local.presign_put("t1/d1/invoice.pdf", content_length=-1)


def test_upload_s3_ensure_bucket_is_idempotent():
    storage = S3Storage(
        endpoint_url="http://seaweedfs:8333",
        public_endpoint_url="http://localhost:8333",
        bucket="docint",
        access_key="docintadmin",
        secret_key="docintadmin",
    )
    not_found = ClientError({"Error": {"Code": "404", "Message": "Not Found"}}, "HeadBucket")
    storage._internal = MagicMock()
    storage._internal.head_bucket.side_effect = [not_found, {}]

    storage.ensure_bucket()
    storage.ensure_bucket()
    assert storage._internal.create_bucket.call_count == 1


def test_upload_complete_streams_sha256_in_chunks():
    class ChunkOnlyStorage:
        def get_bytes(self, key: str) -> bytes:
            raise AssertionError("must stream in chunks, not call get_bytes")

        def iter_chunks(self, key: str, chunk_size: int = 65536):
            yield b"chunk-1-"
            yield b"chunk-2-"
            yield b"chunk-3"

    sha, total, too_large = _stream_sha256_and_size(ChunkOnlyStorage(), "k", max_bytes=1024)
    expected = hashlib.sha256(b"chunk-1-chunk-2-chunk-3").digest()
    assert sha == expected
    assert total == len(b"chunk-1-chunk-2-chunk-3")
    assert too_large is False

    _, total_over, too_large_over = _stream_sha256_and_size(ChunkOnlyStorage(), "k", max_bytes=10)
    assert too_large_over is True
    assert total_over > 10


def test_upload_api_never_imports_graph():
    api_dir = Path(__file__).resolve().parents[2] / "src" / "app" / "api"
    for path in api_dir.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("app.graph"), f"{path.name} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("app.graph"), f"{path.name} imports {node.module}"
