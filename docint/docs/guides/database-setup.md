# Database setup

One PostgreSQL holds the app tables, the job queue, LangGraph checkpoints (from M4), the audit log and, later, vectors.

## Local with Docker

```bash
docker compose up -d postgres
```

This starts `pgvector/pgvector:pg16` on `127.0.0.1:5432` with user and password `postgres` and a database `docint`. Those credentials are for your own machine only.

```bash
cd backend
uv run --env-file .env alembic upgrade head
```

You get 10 app tables plus `alembic_version`:

`tenants`, `documents`, `jobs`, `extractions`, `review_tasks`, `corrections`, `invoice_keys`, `fx_rates`, `outbox`, `audit_log`

## Roles

The migration creates three roles without login. The application must connect as a login user that holds exactly one of them, never as the owner.

```sql
CREATE ROLE api_login    LOGIN PASSWORD '...' IN ROLE docint_api;
CREATE ROLE worker_login LOGIN PASSWORD '...' IN ROLE docint_worker;
```

Row-level security applies to roles that are not superusers. A superuser sees everything, so never test isolation by eye with `postgres`.

## Check isolation by hand

```sql
BEGIN;
SET LOCAL ROLE docint_api;
SELECT count(*) FROM documents;                 -- 0: no tenant set
SELECT set_config('app.tenant_id', '<tenant uuid>', true);
SELECT count(*) FROM documents;                 -- that tenant's rows only
ROLLBACK;
```

The automated version is `tests/integration/test_security.py`.

## Object storage

`docker compose up -d minio` starts MinIO on `127.0.0.1:9000` (console on 9001). No code uses it yet; the upload path arrives in M4.

## Managed Postgres later

Use a direct or session connection, not a transaction-mode pooler: the job queue relies on session advisory locks. Turn on backups and point-in-time recovery before real data.

## Reset

```bash
docker compose down -v        # deletes the local volumes and all data in them
```
