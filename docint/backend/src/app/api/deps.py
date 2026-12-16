"""Request context, role enforcement, tenant-scoped DB transactions, and shared API dependencies."""

from contextlib import asynccontextmanager

from fastapi import Depends, Header, HTTPException, Request
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.api.auth import ROLE_ORDER, TenantContext, verify_token
from app.core.config import Settings
from app.storage import ObjectStorage


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_pool(request: Request) -> AsyncConnectionPool:
    return request.app.state.pool


def get_storage(request: Request) -> ObjectStorage:
    return request.app.state.storage


async def get_tenant_context(
    request: Request,
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> TenantContext:
    """Verify the signed Bearer token and return the tenant/user/role context."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")
    token = authorization.removeprefix("Bearer ").strip()
    ctx = verify_token(token, settings.auth_secret)
    pool = getattr(request.app.state, "pool", None)
    if pool is not None and ctx.jti:
        async with pool.connection() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE docint_api")
                row = await (
                    await conn.execute("SELECT 1 FROM revoked_tokens WHERE jti = %s", (ctx.jti,))
                ).fetchone()
                if row is not None:
                    raise HTTPException(status_code=401, detail="Token has been revoked")
    return ctx


def require_role(min_role: str):
    """Dependency enforcing minimum role rank (`uploader` < `reviewer` < `approver` < `admin`)."""
    required_rank = ROLE_ORDER[min_role]

    async def _check(ctx: TenantContext = Depends(get_tenant_context)) -> TenantContext:
        if ROLE_ORDER.get(ctx.role, 0) < required_rank:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return ctx

    return _check


@asynccontextmanager
async def tenant_tx(pool: AsyncConnectionPool, tenant_id: str):
    """Run one transaction as the tenant-scoped `docint_api` role with RLS enabled."""
    async with pool.connection() as conn:
        async with conn.transaction():
            conn.row_factory = dict_row
            await conn.execute("SET LOCAL ROLE docint_api")
            await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            yield conn
