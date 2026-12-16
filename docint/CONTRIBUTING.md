# Contributing to DocInt

Thank you for helping improve DocInt!

## Ground Rules

1. Read `AGENTS.md`, `backend/AGENTS.md`, and `frontend/AGENTS.md` before making changes.
2. Never commit real invoices, `.env` files, `data/inbox/`, `data/objects/`, or `backend/evals/private/`.
3. Never tune prompts or rules on frozen test sets.
4. Keep `Decimal` for all money values (never `float`).
5. Every new backend behavior requires tests and `uv run ruff check .` clean; every frontend change requires `pnpm lint`, `pnpm build`, and `pnpm test`.

## Local Development

```powershell
# From docint/
.\scripts\check.ps1
```

## Pull Request Checklist

- [ ] `uv run ruff check .` passes
- [ ] `uv run pytest -m "not injection"` passes (and full `pytest` with Postgres)
- [ ] `pnpm lint`, `pnpm build`, and `pnpm test` pass in `frontend/`
- [ ] `uv run python evals/gate.py` passes with no regression
- [ ] No new dependencies added without licence check and 7-day release-age compliance
