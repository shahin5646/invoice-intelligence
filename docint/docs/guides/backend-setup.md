# Backend setup

The backend is already initialised: `pyproject.toml`, the lockfile, a migration and tests are in `backend/`. This guide runs them. The API server and worker process do not exist yet.

## You need

- Python 3.12 or later
- `uv` (tested with 0.11.32; it must accept `exclude-newer = "7 days"`)
- PostgreSQL 16, from `docker compose` or a local install (see `database-setup.md`)

## First run

```bash
docker compose up -d postgres seaweedfs   # from the repo root (Postgres + S3-compatible store (SeaweedFS locally))
cd backend
cp .env.example .env
uv sync
uv run --env-file .env alembic upgrade head
uv run --env-file .env pytest
uv run ruff check .
```

Expected: 63 tests pass and none are skipped. If integration tests show as skipped, `TEST_DATABASE_URL` was not set (did you pass `--env-file .env`?).

## Without Docker

Point both URLs in `.env` at your own server and create the database:

```bash
createdb -h localhost -U postgres docint
```

The `pgvector` extension is not needed until contracts (M10).

## Everyday commands

See "Commands" in `backend/AGENTS.md`.

## Imports (`from app...`)

`uv sync` installs `src/app` as an editable package (`[build-system]` and `[tool.hatch.build.targets.wheel]` in `pyproject.toml`), so `from app...` works from tests and any process using this environment.

## Adding a migration

```bash
uv run alembic revision -m "describe the change"
```

Write the `upgrade()` by hand. There are no SQLAlchemy models yet, so autogenerate has nothing to compare. Review roles, row-level security and indexes in every migration.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| `uv sync` cannot find a version | A pin is newer than 7 days. Wait, or choose the previous release. Don't remove the rule |
| `DATABASE_URL` KeyError from Alembic | Missing `--env-file .env` |
| `role "docint_api" already exists` | Harmless after the first run; the script creates roles only if missing |
| `permission denied to create database` in tests | `TEST_DATABASE_URL` needs a user with that right |
| Port 5432 in use | Stop the other server or change the port in `compose.yaml` and `.env` |

## OpenAI key

Put your key in `backend/.env` as `OPENAI_API_KEY` and set `LLM_MODEL` (see `docs/industry-plan.md`, M2, for candidates). Set a spending limit on the key first. Until M0 nothing calls the model, so the tests need no key. Use synthetic samples only until open decision Q4 is answered.
