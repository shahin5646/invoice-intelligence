"""FastAPI application factory for DocInt."""

import asyncio
import dataclasses
import os
import secrets
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from psycopg_pool import AsyncConnectionPool

from app.antivirus import AntivirusScanner, BasicAntivirusScanner
from app.api.routes_admin import router as admin_router
from app.api.routes_auth import router as auth_router
from app.api.routes_contracts import router as contracts_router
from app.api.routes_documents import batch_router
from app.api.routes_documents import router as documents_router
from app.api.routes_exports import router as exports_router
from app.api.routes_inbound import router as inbound_router
from app.api.routes_review import bulk_review_router
from app.api.routes_review import router as review_router
from app.core.config import Settings, load
from app.storage import ObjectStorage, build_storage

_MIN_AUTH_SECRET_LEN = 32
_PLACEHOLDER_AUTH_SECRETS = frozenset({
    "change-me-in-local-dev",
    "demo-auth-secret-change-me",
})


def validate_auth_secret(secret: str, environment: str) -> None:
    """Enforce >=32-char non-placeholder AUTH_SECRET outside demo mode."""
    if environment.strip().lower() == "demo":
        return
    stripped = secret.strip()
    if not stripped:
        raise RuntimeError("AUTH_SECRET must be set when ENVIRONMENT != demo")
    if stripped in _PLACEHOLDER_AUTH_SECRETS:
        raise RuntimeError("AUTH_SECRET must not be a placeholder value when ENVIRONMENT != demo")
    if len(stripped) < _MIN_AUTH_SECRET_LEN:
        raise RuntimeError(
            f"AUTH_SECRET must be at least {_MIN_AUTH_SECRET_LEN} characters when ENVIRONMENT != demo"
        )


def create_app(
    settings: Settings | None = None,
    *,
    pool: AsyncConnectionPool | None = None,
    storage: ObjectStorage | None = None,
    antivirus: AntivirusScanner | None = None,
) -> FastAPI:
    from_env = settings is None
    cfg = settings or load()
    if cfg.environment.strip().lower() == "demo":
        if not cfg.auth_secret.strip():
            cfg = dataclasses.replace(cfg, auth_secret=secrets.token_urlsafe(32))
    elif from_env:
        validate_auth_secret(cfg.auth_secret, cfg.environment)
    elif not cfg.auth_secret.strip():
        raise RuntimeError("AUTH_SECRET must be set when ENVIRONMENT != demo")
    owns_pool = pool is None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = cfg
        app.state.storage = storage or build_storage(cfg)
        app.state.antivirus = antivirus or BasicAntivirusScanner()
        if owns_pool:
            app_pool = AsyncConnectionPool(cfg.database_url, min_size=1, max_size=10, open=False)
            await app_pool.open()
            if cfg.auth_tenant_id.strip():
                async with app_pool.connection() as conn:
                    await conn.execute(
                        "INSERT INTO tenants (id, name) VALUES (%s, %s) ON CONFLICT (id) DO NOTHING",
                        (cfg.auth_tenant_id.strip(), "default"),
                    )
            app.state.pool = app_pool
        else:
            app.state.pool = pool
        try:
            yield
        finally:
            if owns_pool:
                await app.state.pool.close()

    app = FastAPI(title="DocInt API", version="0.1.0", lifespan=lifespan)
    if cfg.allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(cfg.allowed_origins),
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    app.include_router(auth_router)
    app.include_router(admin_router)
    app.include_router(documents_router)
    app.include_router(batch_router)
    app.include_router(inbound_router)
    app.include_router(review_router)
    app.include_router(bulk_review_router)
    app.include_router(exports_router)
    app.include_router(contracts_router)

    @app.get("/healthz")
    async def healthz() -> dict:
        return {
            "status": "ok",
            "environment": cfg.environment,
            "demo_fake_model": (
                cfg.environment.strip().lower() == "demo"
                and cfg.llm_provider.strip().lower() == "fake"
            ),
            "bulk_approve_enabled": cfg.bulk_approve_enabled,
            "max_files_per_batch": cfg.max_files_per_batch,
        }

    return app


def prepare_demo_auth_env() -> None:
    """Populate ephemeral demo credentials when running in ENVIRONMENT=demo."""
    if os.environ.get("ENVIRONMENT", "development").strip().lower() != "demo":
        return
    if not os.environ.get("AUTH_SECRET", "").strip():
        os.environ["AUTH_SECRET"] = secrets.token_urlsafe(32)
    if not os.environ.get("AUTH_PASSWORD", "").strip():
        generated = secrets.token_urlsafe(12)
        os.environ["AUTH_PASSWORD"] = generated
        print(f"[demo] Generated admin AUTH_PASSWORD (printed once): {generated}", flush=True)


def main() -> None:
    """Run the FastAPI server with Windows SelectorEventLoop support for psycopg."""
    import uvicorn

    prepare_demo_auth_env()

    host = os.environ.get("DOCINT_HOST", "127.0.0.1")
    port = int(os.environ.get("DOCINT_PORT", "8000"))
    config = uvicorn.Config(create_app(), host=host, port=port)
    server = uvicorn.Server(config)
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    asyncio.run(server.serve(), loop_factory=loop_factory)


if __name__ == "__main__":
    main()
