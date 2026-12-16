"""Unit security tests for bearer token signing and verification."""

import uuid

import pytest
from fastapi import HTTPException

from app.api.auth import hash_password, sign_token, verify_password, verify_token

pytestmark = pytest.mark.security


def test_bearer_token_roundtrip_and_tamper_rejection():
    tenant_id = str(uuid.uuid4())
    user_id = str(uuid.uuid4())
    secret = "unit-test-secret"
    token = sign_token(
        tenant_id=tenant_id,
        user_id=user_id,
        role="reviewer",
        secret=secret,
        ttl_s=60,
        now=1000,
    )
    ctx = verify_token(token, secret, now=1030)
    assert ctx.tenant_id == tenant_id
    assert ctx.user_id == user_id
    assert ctx.role == "reviewer"

    # Expired token rejected
    with pytest.raises(HTTPException) as exp_exc:
        verify_token(token, secret, now=1060)
    assert exp_exc.value.status_code == 401

    # Tampered signature rejected
    body, sig = token.split(".")
    bad_sig = ("A" if sig[0] != "A" else "B") + sig[1:]
    with pytest.raises(HTTPException) as sig_exc:
        verify_token(f"{body}.{bad_sig}", secret, now=1030)
    assert sig_exc.value.status_code == 401

    # Wrong secret rejected
    with pytest.raises(HTTPException) as sec_exc:
        verify_token(token, "wrong-secret", now=1030)
    assert sec_exc.value.status_code == 401


def test_password_scrypt_hash_and_verify():
    pw_hash = hash_password("correct-horse-battery")
    assert pw_hash.startswith("scrypt$")
    assert verify_password("correct-horse-battery", pw_hash) is True
    assert verify_password("wrong-password", pw_hash) is False
    assert verify_password("x", "invalid-format") is False
