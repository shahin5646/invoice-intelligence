# Starter apply log

How this starter was put together and what was checked. Written 2026-12-05, updated 2026-12-12. Nothing here is a claim about a real model, real invoices or real users.

## 1. What the starter contains

| Part | Source | State |
|---|---|---|
| `docs/architecture.md` | Draft v3, with §1a added and code listings replaced by pointers to the real files | Design; sections 5, 11 and 22 match the code |
| Graph, queue, worker step, parsing, GSTIN, schema, migration, tests, scorer | Code written and run during the design work, reorganised under `backend/src/app/` | 63 tests pass |
| `docs/production-checklist.md`, `checklist-audit.md` | Your eight areas, 32 items, written as items with "Done when" | Audit verdicts cite test names |
| `docs/industry-plan.md` | Milestones M0 to M11 | Sizes are estimates |
| `docs/client-brief.md` | Written from your idea note | **Fictional client** |
| `AGENTS.md` files, `.agents/rules/`, guides | Modelled on the structure of the reference starter | Conventions only, not its content |

## 2. Changes found while assembling

1. `tenants` lacked row-level security: the API role could read every tenant's settings. Fixed in `0001_rls.sql`, with `test_tenant_settings_are_private`.
2. A delayed-retry check from the earlier code had no test here. Added `test_failed_job_is_requeued_with_a_delay`.
3. On 2026-12-05 the 7-day dependency rule rejected `langgraph` 1.2.25, so the lock used 1.2.24. On 2026-12-12 that version was old enough, so the lock moved to 1.2.25 with `langchain` 1.5.2 and `langchain-core` 1.9.0, and the full suite was rerun. `langgraph` 1.3.x exists but is younger than 7 days.
4. The first draft of the frontend note put the release-age setting in `.npmrc`. It is in `pnpm-workspace.yaml` (see section 5).

## 3. ASSUMED (confirm)

- India GST is the first tax pack.
- English first, Bengali in M11.
- A single login is enough for the student edition.
- The client is Meridian Books, fictional.
- Every row of `architecture.md` §1a.
- The review field shape in `frontend/AGENTS.md`.

## 4. TBD: owner?

OpenAI model name, budget, whether documents may go to OpenAI and under which terms and region, source of the 65 evaluation invoices, auth provider, hosting, tracing tool, first accounting target. All are in `industry-plan.md` section 7.

## 5. Verification performed

| Check | Result |
|---|---|
| `uv run pytest` with `TEST_DATABASE_URL` set | 63 passed on PostgreSQL 16 and LangGraph 1.2.25 |
| `uv run ruff check .` | Clean |
| `alembic upgrade head` on an empty database | 10 tables plus `alembic_version` |
| `python3 data/make_samples.py` | 15 PDFs with readable text and 15 truth files; one page checked visually |
| Frontend scaffold in a scratch copy: `pnpm create vite`, `pnpm install`, `pnpm add react-router`, `pnpm add -D tailwindcss @tailwindcss/vite vitest`, `pnpm build`, `pnpm lint` | Passed with pnpm 10.28.0. With `minimumReleaseAge: 10080`, pnpm installed `@vitejs/plugin-react` 6.3.0 and `vite` 8.4.0, not the releases of 2 and 2 December that the registry also had |
| Clean unpack of the zip, then the same backend steps | See the delivery message |

Not run: a real OpenAI call (no key), Docker (`compose.yaml` was not started; a local Postgres 16 was used instead), a real model, OCR, the browser, pnpm 11.

## 6. Open items for the next person

- Create LangGraph's checkpoint tables in a migration and grant them to the worker role only.
- Write the real services for the graph (M1 to M4).
- Wire Tailwind and shadcn in the frontend (M5).
- Replace the fictional client brief if a real client exists.
