"""HMAC-SHA256 bearer token signing, verification, and role checks (stdlib only)."""

import base64
import hashlib
import hmac
import json
import os
import time
import uuid
from dataclasses import dataclass

from fastapi import HTTPException

ROLE_ORDER = {"uploader": 1, "reviewer": 2, "approver": 3, "admin": 4}
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    """Hash a password with stdlib scrypt (`scrypt$salt_hex$hash_hex`)."""
    raw_salt = salt if salt is not None else os.urandom(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=raw_salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P
    )
    return f"scrypt${raw_salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored `scrypt$salt$hash` string in constant time."""
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "scrypt":
        return False
    try:
        salt = bytes.fromhex(parts[1])
        expected = bytes.fromhex(parts[2])
    except ValueError:
        return False
    actual = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P
    )
    return hmac.compare_digest(actual, expected)


@dataclass(frozen=True)
class TenantContext:
    tenant_id: str
    user_id: str
    role: str
    jti: str = ""
    exp: int = 0


def _b64_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def sign_token(
    *,
    tenant_id: str,
    user_id: str,
    role: str,
    secret: str,
    ttl_s: int = 86400,
    now: int | None = None,
    jti: str | None = None,
) -> str:
    if not secret:
        raise RuntimeError("AUTH_SECRET is not configured")
    if role not in ROLE_ORDER:
        raise ValueError(f"Unsupported role: {role}")
    uuid.UUID(tenant_id)
    uuid.UUID(user_id)
    issued = int(time.time()) if now is None else now
    token_jti = jti or str(uuid.uuid4())
    payload = {
        "sub": user_id,
        "tenant_id": tenant_id,
        "role": role,
        "exp": issued + ttl_s,
        "jti": token_jti,
    }
    body = _b64_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = _b64_encode(hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{sig}"


def verify_token(token: str, secret: str, *, now: int | None = None) -> TenantContext:
    if not secret:
        raise HTTPException(status_code=503, detail="Auth is not configured")
    parts = token.split(".")
    if len(parts) != 2:
        raise HTTPException(status_code=401, detail="Invalid bearer token")
    body, sig = parts
    expected = _b64_encode(hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expected):
        raise HTTPException(status_code=401, detail="Invalid bearer token")
    try:
        payload = json.loads(_b64_decode(body))
        tenant_id = str(uuid.UUID(payload["tenant_id"]))
        user_id = str(uuid.UUID(payload["sub"]))
        role = str(payload["role"])
        exp = int(payload["exp"])
        jti = str(payload.get("jti", ""))
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Malformed bearer token") from exc
    if role not in ROLE_ORDER:
        raise HTTPException(status_code=401, detail="Invalid role")
    current = int(time.time()) if now is None else now
    if exp <= current:
        raise HTTPException(status_code=401, detail="Token expired")
    return TenantContext(tenant_id=tenant_id, user_id=user_id, role=role, jti=jti, exp=exp)
