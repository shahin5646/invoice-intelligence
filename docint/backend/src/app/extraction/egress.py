"""Data-egress guard blocking remote LLM calls on non-synthetic documents until Q4 is approved."""

from __future__ import annotations

import hashlib
import os
import sys
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class RemoteEgressBlockedError(RuntimeError):
    """Raised when a remote LLM would be called on a non-synthetic document without Q4 approval."""


def llm_endpoint_host(base_url: str | None = None) -> str:
    """Return only the hostname of the configured LLM endpoint (never credentials)."""
    url = (base_url if base_url is not None else os.environ.get("OPENAI_BASE_URL", "")).strip()
    if not url:
        return "api.openai.com"
    return (urlparse(url).hostname or "").strip().lower() or "unknown"


def parse_allowed_hosts(raw: str | Sequence[str] | None) -> frozenset[str]:
    """Parse a comma-separated string or sequence of hostnames/IPs into lowercase strings."""
    if raw is None:
        return frozenset()
    if isinstance(raw, str):
        items = raw.split(",")
    else:
        items = list(raw)
    return frozenset(h.strip().lower() for h in items if h and h.strip())


def is_remote_url(url: str) -> bool:
    """Return True unless `url` targets localhost, 127.0.0.1, or ::1."""
    host = (urlparse(url.strip()).hostname or "").strip().lower()
    return host not in _LOCAL_HOSTS


def allow_remote_egress_from_env() -> bool:
    return os.environ.get("ALLOW_REMOTE_LLM_ON_REAL_DATA", "false").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def is_remote_llm_endpoint(
    llm_provider: str,
    base_url: str | None = None,
    allowed_hosts: Sequence[str] | str | None = None,
) -> bool:
    """Return True unless the model is fake/unset, local, or listed in LLM_ALLOWED_HOSTS."""
    provider = (llm_provider or "").strip().lower()
    if provider in ("", "fake"):
        return False
    host = llm_endpoint_host(base_url)
    if host in _LOCAL_HOSTS:
        return False
    allowed = parse_allowed_hosts(
        os.environ.get("LLM_ALLOWED_HOSTS", "") if allowed_hosts is None else allowed_hosts
    )
    return host not in allowed


def check_remote_service_egress(
    url: str,
    *,
    allowed_hosts: Sequence[str] | str | None = None,
    service: str = "service",
) -> None:
    """Block sending document content to a non-local service URL unless host is in its allow-list."""
    host = (urlparse(url.strip()).hostname or "").strip().lower()
    if host in _LOCAL_HOSTS:
        return
    env_var = f"{service.upper()}_ALLOWED_HOSTS"
    allowed = parse_allowed_hosts(
        os.environ.get(env_var, "") if allowed_hosts is None else allowed_hosts
    )
    if host in allowed:
        return
    raise RemoteEgressBlockedError(
        f"remote {service} endpoint not approved for real data (Q4)"
    )


@lru_cache(maxsize=1)
def synthetic_sample_sha256s() -> frozenset[str]:
    """Compute SHA-256 hashes of synthetic sample PDFs (fails closed if unavailable)."""
    docint_root = Path(__file__).resolve().parents[4]
    data_dir = docint_root / "data"
    hashes: set[str] = set()
    if str(data_dir) not in sys.path:
        sys.path.insert(0, str(data_dir))
    try:
        from make_samples import CASES, SCAN_CASES, build, pdf, render_scan_png  # type: ignore[import-not-found]

        for case in CASES:
            lines, _ = build(case)
            pdf_bytes = pdf(lines)
            hashes.add(hashlib.sha256(pdf_bytes).hexdigest())
            if case[0] in SCAN_CASES:
                try:
                    hashes.add(hashlib.sha256(render_scan_png(pdf_bytes)).hexdigest())
                except ImportError:
                    pass
    except Exception as exc:
        raise RemoteEgressBlockedError(
            "remote model not approved for real data (Q4): cannot build synthetic hash list"
        ) from exc

    samples_dir = data_dir / "samples"
    if samples_dir.is_dir():
        for ext in ("*.pdf", "*.png"):
            for sample_path in samples_dir.glob(ext):
                hashes.add(hashlib.sha256(sample_path.read_bytes()).hexdigest())

    if not hashes:
        raise RemoteEgressBlockedError(
            "remote model not approved for real data (Q4): empty synthetic hash list"
        )
    return frozenset(hashes)


def check_remote_egress_allowed(
    doc_bytes: bytes | None,
    *,
    remote_llm_egress: bool,
    allow_remote_llm_on_real_data: bool,
) -> bool:
    """Fail-closed egress guard. Returns True iff a non-synthetic document is allowed via flag."""
    if not remote_llm_egress:
        return False
    if not doc_bytes or not isinstance(doc_bytes, (bytes, bytearray)):
        if allow_remote_llm_on_real_data:
            return True
        raise RemoteEgressBlockedError("remote model not approved for real data (Q4)")

    try:
        digest = hashlib.sha256(doc_bytes).hexdigest()
        is_synthetic = digest in synthetic_sample_sha256s()
    except RemoteEgressBlockedError:
        if allow_remote_llm_on_real_data:
            return True
        raise
    except Exception as exc:
        if allow_remote_llm_on_real_data:
            return True
        raise RemoteEgressBlockedError("remote model not approved for real data (Q4)") from exc

    if is_synthetic:
        return False
    if allow_remote_llm_on_real_data:
        return True
    raise RemoteEgressBlockedError("remote model not approved for real data (Q4)")


def require_remote_eval_approval(
    paths: Sequence[Path],
    *,
    llm_provider: str = "openai",
    base_url: str | None = None,
) -> None:
    """Refuse eval scripts from sending inbox/private files to a remote LLM without explicit env flag."""
    if not is_remote_llm_endpoint(llm_provider, base_url):
        return
    if allow_remote_egress_from_env():
        return
    for p in paths:
        norm = str(p).replace("\\", "/").lower()
        if "/data/inbox" in norm or "/evals/private" in norm:
            msg = (
                "REFUSED: remote model not approved for real data (Q4). "
                "Set ALLOW_REMOTE_LLM_ON_REAL_DATA=true in .env to run on inbox/private files."
            )
            print(msg, file=sys.stderr)
            raise RemoteEgressBlockedError(msg)
