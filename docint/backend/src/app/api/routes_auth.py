"""Multi-tenant DB user auth (signup, login, logout/revocation, email verification, password reset)."""

import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from app.api.auth import ROLE_ORDER, TenantContext, hash_password, sign_token, verify_password
from app.api.deps import get_pool, get_settings, get_tenant_context
from app.core.config import Settings

router = APIRouter(prefix="/auth", tags=["auth"])


def _hash_lifecycle_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    tenant_id: str
    role: str


class SignupRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    email: str = Field(..., min_length=5, max_length=255)
    password: str = Field(..., min_length=8, max_length=128)
    organization_name: str = Field(..., min_length=1, max_length=128)


class SignupResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    tenant_id: str
    user_id: str
    role: str
    email_verified: bool
    verification_token: str | None = None


class VerifyEmailRequest(BaseModel):
    token: str = Field(..., min_length=1)


class PasswordResetRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=255)


class PasswordResetConfirmRequest(BaseModel):
    token: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=8, max_length=128)


@router.post("/login", response_model=LoginResponse)
async def login(
    body: LoginRequest,
    settings: Settings = Depends(get_settings),
    pool=Depends(get_pool),
) -> LoginResponse:
    if not settings.auth_secret:
        raise HTTPException(status_code=503, detail="Auth is not configured")

    if pool is not None:
        async with pool.connection() as conn:
            async with conn.transaction():
                conn.row_factory = dict_row
                await conn.execute("SET LOCAL ROLE docint_api")
                row = await (
                    await conn.execute(
                        "SELECT id, tenant_id, password_hash, role, active FROM auth_lookup_user(%s)",
                        (body.username.strip(),),
                    )
                ).fetchone()
        if row is not None:
            if not row["active"] or not verify_password(body.password, row["password_hash"]):
                raise HTTPException(status_code=401, detail="Invalid credentials")
            token = sign_token(
                tenant_id=str(row["tenant_id"]),
                user_id=str(row["id"]),
                role=row["role"],
                secret=settings.auth_secret,
                ttl_s=settings.auth_token_ttl_s,
            )
            return LoginResponse(
                access_token=token,
                tenant_id=str(row["tenant_id"]),
                role=row["role"],
            )

    if not (settings.auth_username and settings.auth_password and settings.auth_tenant_id):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    user_ok = hmac.compare_digest(body.username, settings.auth_username)
    pass_ok = hmac.compare_digest(body.password, settings.auth_password)
    if not (user_ok and pass_ok):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    role = settings.auth_role if settings.auth_role in ROLE_ORDER else "admin"
    user_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"docint:{settings.auth_username}"))
    token = sign_token(
        tenant_id=settings.auth_tenant_id,
        user_id=user_id,
        role=role,
        secret=settings.auth_secret,
        ttl_s=settings.auth_token_ttl_s,
    )
    return LoginResponse(
        access_token=token,
        tenant_id=settings.auth_tenant_id,
        role=role,
    )


@router.post("/signup", response_model=SignupResponse, status_code=201)
async def signup(
    body: SignupRequest,
    settings: Settings = Depends(get_settings),
    pool=Depends(get_pool),
) -> SignupResponse:
    if not settings.auth_secret:
        raise HTTPException(status_code=503, detail="Auth is not configured")
    if pool is None:
        raise HTTPException(status_code=503, detail="Database is required for self-service signup")

    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    pw_hash = hash_password(body.password)
    verify_raw = secrets.token_urlsafe(32)
    verify_hash = _hash_lifecycle_token(verify_raw)

    try:
        async with pool.connection() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE docint_api")
                await conn.execute(
                    "SELECT auth_signup_user(%s, %s, %s, %s, %s, %s, %s)",
                    (
                        tenant_id,
                        body.organization_name.strip(),
                        user_id,
                        body.username.strip(),
                        body.email.strip().lower(),
                        pw_hash,
                        verify_hash,
                    ),
                )
    except UniqueViolation as exc:
        raise HTTPException(status_code=409, detail="Username or email already exists") from exc

    token = sign_token(
        tenant_id=str(tenant_id),
        user_id=str(user_id),
        role="admin",
        secret=settings.auth_secret,
        ttl_s=settings.auth_token_ttl_s,
    )
    expose_token = settings.environment.strip().lower() != "production"
    return SignupResponse(
        access_token=token,
        tenant_id=str(tenant_id),
        user_id=str(user_id),
        role="admin",
        email_verified=False,
        verification_token=verify_raw if expose_token else None,
    )


@router.post("/verify-email")
async def verify_email(body: VerifyEmailRequest, pool=Depends(get_pool)) -> dict[str, bool]:
    if pool is None:
        raise HTTPException(status_code=503, detail="Database is required")
    token_hash = _hash_lifecycle_token(body.token)
    async with pool.connection() as conn:
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE docint_api")
            row = await (
                await conn.execute("SELECT auth_verify_email(%s) AS uid", (token_hash,))
            ).fetchone()
    uid = row[0] if isinstance(row, tuple) else (row["uid"] if row else None)
    if uid is None:
        raise HTTPException(status_code=400, detail="Invalid verification token")
    return {"verified": True}


@router.post("/logout")
async def logout(
    ctx: TenantContext = Depends(get_tenant_context),
    pool=Depends(get_pool),
) -> dict[str, bool]:
    if pool is not None and ctx.jti:
        exp_dt = datetime.fromtimestamp(ctx.exp, tz=timezone.utc)
        async with pool.connection() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE docint_api")
                await conn.execute(
                    """INSERT INTO revoked_tokens (jti, expires_at)
                       VALUES (%s, %s)
                       ON CONFLICT (jti) DO NOTHING""",
                    (ctx.jti, exp_dt),
                )
    return {"revoked": True}


@router.post("/password-reset/request")
async def request_password_reset(
    body: PasswordResetRequest,
    settings: Settings = Depends(get_settings),
    pool=Depends(get_pool),
) -> dict[str, str | bool | None]:
    if pool is None:
        raise HTTPException(status_code=503, detail="Database is required")
    reset_raw = secrets.token_urlsafe(32)
    reset_hash = _hash_lifecycle_token(reset_raw)
    expires_at = datetime.now(tz=timezone.utc) + timedelta(hours=1)
    async with pool.connection() as conn:
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE docint_api")
            row = await (
                await conn.execute(
                    "SELECT auth_request_password_reset(%s, %s, %s) AS uid",
                    (body.email.strip().lower(), reset_hash, expires_at),
                )
            ).fetchone()
    uid = row[0] if isinstance(row, tuple) else (row["uid"] if row else None)
    expose_token = settings.environment.strip().lower() != "production" and uid is not None
    return {"requested": True, "reset_token": reset_raw if expose_token else None}


@router.post("/password-reset/confirm")
async def confirm_password_reset(
    body: PasswordResetConfirmRequest,
    pool=Depends(get_pool),
) -> dict[str, bool]:
    if pool is None:
        raise HTTPException(status_code=503, detail="Database is required")
    reset_hash = _hash_lifecycle_token(body.token)
    new_hash = hash_password(body.new_password)
    async with pool.connection() as conn:
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE docint_api")
            row = await (
                await conn.execute(
                    "SELECT auth_confirm_password_reset(%s, %s) AS uid",
                    (reset_hash, new_hash),
                )
            ).fetchone()
    uid = row[0] if isinstance(row, tuple) else (row["uid"] if row else None)
    if uid is None:
        raise HTTPException(status_code=400, detail="Invalid or expired password reset token")
    return {"reset": True}
