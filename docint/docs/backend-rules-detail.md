# Backend rules: detail

Detail behind `backend/AGENTS.md`. The hard rules stay in that file; this file holds the layout, database notes, domain gotchas and tests.

## Layout

Create files when a feature needs them, not in advance. "now" exists in this starter.

```text
backend/
├── pyproject.toml  uv.lock  alembic.ini  .env.example          now
├── src/app/
│   ├── core/        config.py                                  now
│   ├── graph/       builder.py  runner.py                      now;  services.py (M4)
│   ├── jobs/        jobqueue.py  worker.py                     now;  __main__.py (M4), publisher.py (M8)
│   ├── extraction/  schema_llm.py  extract.py  model.py        now;  normalize.py (M2)
│   ├── money/       parsing.py                                 now;  currency.py  dates.py (M2)
│   ├── rules/       gstin.py                                   now;  registry.py  core.py  packs/ (M3)
│   ├── reading/     preprocess.py  digital_pdf.py  ocr.py      M1;   qr.py (M3)
│   ├── prompts/     versioned prompt files                     M2
│   ├── api/         HTTP only: thin                            M4
│   ├── memory/      vendor_store.py                            M9
│   ├── rag/         segment.py  search.py  risks.py            M10
│   └── sinks/       base.py  csv_sink.py (M5), others (M8)
├── migrations/      env.py  versions/  sql/                    now
├── evals/           golden_v0_build.py  run_eval.py  datasets/ now;  results/ is gitignored
└── tests/           unit/  integration/  fakes.py  scenarios.py now
```

Dependencies point one way: `api` and `jobs` → `graph` → `extraction`, `reading`, `rules`, `money`. `rules/` and `money/` import no model, graph or database code, so they test in milliseconds. Nothing imports from `api`.

## Database and migrations

- Alembic owns schema changes. `0001` runs `migrations/sql/0001_schema.sql` and `0001_rls.sql`. Add a new revision for every later change once anyone has real data; do not edit `0001` after that.
- Roles: `docint_api`, `docint_worker`, `docint_publisher`. They are `NOLOGIN`; create login users and grant one role each. Roles are shared by the whole Postgres cluster.
- Every tenant table has `tenant_id`, forced row-level security and composite foreign keys that include it. A new tenant table needs all three and an isolation test.
- Only workers read all jobs; only the publisher reads all outbox rows.
- The queue needs a **dedicated autocommit connection per worker slot**: the advisory lock lives on that session. A transaction-mode pooler breaks it.
- `CLAIM_WINDOW` (500) must stay above the number of jobs that can run at once across all workers.
- **Not done yet:** creating LangGraph's checkpoint tables with `checkpointer.setup()` during migration and granting them to the worker role only (M4).

## Graph rules

- Attempts and timeouts live in one table, `LIMITS` in `graph/builder.py`. Change numbers there only.
- `NodeTimeoutError` does not subclass `TimeoutError`, so `is_transient` names it.
- Nodes in `QUARANTINE_ON_FAILURE` quarantine on final failure. Later nodes let the job fail and resume.
- A resume job applies only to the task it names; a stale or repeated job does nothing.
- Invoke with `durability="sync"`.
- A timeout does not stop work already running in a thread. Use killable processes for OCR and parsing.
- Changing topology can strand paused threads. Test resume from an old checkpoint, or drain reviews first.

## Domain notes that cause bugs

- **Lakh grouping.** `12,34,567.00` is valid for INR and BDT. Do not "clean" commas before checking the grouping.
- **Bengali digits** are converted before parsing, including mixed strings.
- **Decimal places depend on the currency** (JPY 0, KWD 3). Parsing takes the exponent; do not assume 2.
- **`$` and `Rs` are ambiguous.** They need a printed code, a confident jurisdiction or a person.
- **Currency markers** in `money/parsing.py` cover BDT, INR and USD only. Others are flagged until added.
- **Dates:** day-first for IN and BD. Never guess `03/04/26`.
- **Evidence match is whole-token:** `100` must not match `1,100` or `100.50`.
- **Fiscal years differ:** April to March (India), July to June (Bangladesh), calendar for `GENERIC`. The duplicate key depends on it.
- **Duplicate keys are written in `finalize`**, not at validation; two copies can pass validation together.
- **A GSTIN check digit proves the format, not that the business exists.**
- **Synthetic samples are far easier than real scans.** Never report their accuracy.

## Provider and process rules

- Model clients: `max_retries=0`, a request timeout, and a per-process semaphore sized to the provider's rate limit.
- Record model, prompt version and schema version on every extraction.
- At most one format retry; then the document goes to review.
- OCR and PDF parsing run with memory and CPU limits and no network.

## Egress, logging and safety rules

- Only the extraction call (and later contract calls) may send document text outside. It goes through one function, so it can be audited and switched off per tenant.
- Send the least needed: page text, and page images only if the bake-off shows they pay for themselves.
- Mask personal data in traces. Never log document text or field values.
- Recompute the file hash on the server. Reject mismatches, oversize files and too many pages.
- Exported text cells starting with `=`, `+`, `-`, `@`, tab or carriage return get a leading `'`; numeric cells stay numeric.

## Tests

| Where | What | Needs |
|---|---|---|
| `tests/unit/test_graph.py` | 12 graph scenarios with an in-memory checkpointer | nothing |
| `tests/unit/test_money.py`, `test_gstin.py`, `test_extract.py`, `test_evals.py` | parsing, evidence, check digit, format retry, model factory, schema conversion, scorer | nothing |
| `tests/integration/test_graph_postgres.py` | the same 12 scenarios on a Postgres checkpointer | Postgres |
| `tests/integration/test_queue.py` | lock and reclaim, poison job, delayed retry, concurrent claims, worker to graph | Postgres |
| `tests/integration/test_security.py` | tenant isolation, private tenant settings, insert-only audit, cross-tenant reference, duplicate key | Postgres |

Integration tests create and drop a database per test, so `TEST_DATABASE_URL` must belong to a user who may do that. Without it they are **skipped**, which is not a pass.

## Tests required per change

| Change | Test it needs |
|---|---|
| New node or edge | A scenario in `scenarios.py` (runs on both checkpointers) |
| New rule | Table-driven pass and fail cases, including the planted sample if there is one |
| Parsing or currency | A case per format, including one that must return `None` |
| New table or grant | Isolation and permission test marked `security` |
| New write in a node | Run the node twice; one effect |
| Prompt or schema | Evaluation run on the dev set, counts recorded |
| Upload or export | Hostile file, wrong hash, formula-injection cell |
