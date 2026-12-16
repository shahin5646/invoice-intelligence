# Self-Hosting DocInt

## Prerequisites

- Docker & Docker Compose
- PostgreSQL 16 with `pgvector` (included in `compose.yaml`)
- S3-compatible object storage (SeaweedFS included in `compose.yaml`)
- ClamAV (`clamd`, included in `compose.yaml` under `prod` / `demo` profiles)

## Environment Setup

1. Copy `.env.example` to `.env` and `backend/.env.example` to `backend/.env`.
2. Set strong credentials (`POSTGRES_PASSWORD`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `AUTH_SECRET` >= 32 chars).
3. Configure `OCR_MODE=auto` and `OCR_LANG=en+bn` (for English + Bengali).
4. Configure `ANTIVIRUS_MODE=clamd`, `RETENTION_DAYS=30`, `RATE_LIMIT_PER_MINUTE=60`, and `GLOBAL_DAILY_DOC_CAP`.
5. Keep `ALLOW_REMOTE_LLM_ON_REAL_DATA=false` unless using a self-hosted or approved zero-retention LLM endpoint listed in `LLM_ALLOWED_HOSTS`.

## Running with Docker Compose

```bash
docker compose --profile prod up -d --build
```

## Scheduled Retention Purge

Run periodically via cron / Task Scheduler:

```bash
uv run --env-file .env python -m app.retention
```
