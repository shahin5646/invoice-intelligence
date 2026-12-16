# Backend: agent notes

This is the Python backend for DocInt: the workflow graph, the job queue and worker, extraction, validation rules and, from M4, the API. Read `../docs/architecture.md` first (and `../docs/industry-plan.md` for build order); this file adds the backend rules. It is self-contained.

A wrong amount in the books or a cross-tenant leak is a product failure, so correctness comes before speed of delivery.

## Non-negotiable rules

1. **The graph is a fixed `StateGraph`**, not a tool-calling agent. New behavior is a node or an edge with a test.
2. **State holds ids and storage keys only.** Never file bytes, OCR dumps or extracted values.
3. **Nothing with side effects before `interrupt()`.** The node runs again from the top on resume.
4. **Every node is safe to run twice.** Writes are upserts on a stated key (`../docs/architecture.md` §13.2).
5. **`thread_id = tenant:document:run`.** A reprocess is a new run. A thread id is not a lock; the per-document advisory lock is.
6. **The API writes rows and jobs and never calls the graph.** A decision, its audit events and the resume job commit in one transaction.
7. **Retries belong to the node's `RetryPolicy`.** Model clients are built with `max_retries=0`. Only transient errors retry.
8. **Failures after review never quarantine.** The job retries and resumes at the failed node, so a person's work survives.
9. **Money is `Decimal`.** Parsing returns `None` for anything ambiguous; the caller flags it.
10. **Evidence is checked on the value as printed**, before normalisation. Fields typed by a person skip the check and are marked `source: "human"`.
11. **Rules are pure functions** with an id, a severity and table-driven tests. Database facts are loaded first and passed in.
12. **Tenant is set per transaction** (`set_config('app.tenant_id', ..., true)`) from the authenticated context, never from a request body or a document. The app never connects as the table owner.
13. **The audit table is insert-only.** Never add an `UPDATE` or `DELETE` grant on it.
14. **Never log document text, field values or secrets.** Log ids, node names, error classes, counts, latency and cost.

## Detail (read before touching these areas)

The rest of the backend rules are in `../docs/backend-rules-detail.md`. Section names quoted in this file are in that document.

| You are changing | Read |
|---|---|
| Any new file or folder | Layout |
| Schema, migrations, roles, the job queue | Database and migrations |
| Nodes, edges, retries, timeouts, resume | Graph rules |
| Reading, extraction, parsing, currencies, tax rules | Domain notes that cause bugs |
| Any model or OCR call | Provider and process rules |
| Logs, traces, uploads, exports | Egress, logging and safety rules |
| Any change at all | Tests required per change |

## Commands

Run from `backend/`.

```bash
uv sync                                        # install
uv run pytest -m "not integration"             # fast suite: no database
uv run --env-file .env pytest                  # everything; needs TEST_DATABASE_URL
uv run --env-file .env pytest -m security      # tenant isolation and audit (must always pass)
uv run ruff check .
uv run --env-file .env alembic upgrade head    # apply migrations
uv run --env-file .env python -m app.api.main       # API server
uv run --env-file .env python -m app.jobs.worker    # worker process
uv run --env-file .env python -m app.jobs.publisher # outbox publisher process
python3 ../data/make_samples.py                # synthetic invoices
python3 evals/golden_v0_build.py               # rebuild the golden file from the generator
python3 evals/run_eval.py --golden evals/datasets/golden_v0.jsonl --predictions evals/results/run.jsonl
```

## Dependency policy

- **Prefer the standard library:** `decimal`, `datetime`, `uuid`, `re`, `unicodedata`, `dataclasses`, `asyncio`, `json`, `pathlib`.
- **Pin exact versions.** `uv` is set to `exclude-newer = "7 days"`; do not loosen it.
- **Check the licence** before adding a PDF or OCR package (PyMuPDF is AGPL; see `../docs/architecture.md` §6.1).
- Ask before adding any dependency, and say why in the commit message.
- Upgrading `langgraph` or `langgraph-checkpoint-postgres` needs the full graph suite on real Postgres.
- **LangChain 1.x:** build models only through `extraction/model.py` (`init_chat_model`, `max_retries=0`). The provider is OpenAI (`langchain-openai`); the model name comes from `LLM_MODEL`, chosen by the bake-off. Another provider needs its own LangChain package and the owner's agreement. Don't import `langchain-classic`, `langchain-community` or `langgraph.prebuilt` agent helpers.

## Code style

- Type hints on public functions and module-level names. Don't annotate every local.
- Graph nodes and service methods are `async` (node timeouts require it). CPU work (OCR, parsing) runs in a process that can be killed, not a thread.
- Small, obvious functions. Extract on the third caller, not a hypothetical one.
- Validate at boundaries only: HTTP input, model output, database writes, untrusted files.
- Comments explain *why*, never *what*.
- Prompts live in `src/app/prompts/` as versioned files, never as inline strings.
- Line length 110; `ruff` rules `E`, `F`, `I`.

## Configuration

- `app.core.config` is the only module in `app/` that reads the environment. `migrations/env.py` (`DATABASE_URL`) and the integration tests (`TEST_DATABASE_URL`) are the two exceptions.
- It reads `DATABASE_URL`, `WORKER_SLOTS`, `LLM_PROVIDER` and `LLM_MODEL` today. The other names in `.env.example` are placeholders; add each to `config.py` when code first uses it.
- Fail fast at startup when a required variable is missing.
- No model names, thresholds, tax rates or keys hard-coded. Tax slabs and tolerances are configuration, because they change.

## Anti-patterns (rejected)

- `os.getenv` in modules.
- `float` anywhere near money.
- Calling the graph from a web request.
- `interrupt()` after a write in the same node.
- Treating the checkpoint history as the audit trail.
- A broker beside the `jobs` table without a measured bottleneck.
- Over-catching `Exception` just to log and re-raise.
- Giving the extraction model tools, or letting model text choose the next node.
- Filtering by tenant in Python after reading.
- Claiming "exactly once" delivery. It is at-least-once to a receiver that detects repeats.

## How to work

- State assumptions. If something is unclear, ask.
- Write the minimum that solves the problem. Touch only what you must.
- Turn the task into a check you can run, and run it.
- If you cannot run a command (no database, keys or network), say so. Don't claim it passed.
- Never commit `.env`, keys, real documents or generated results.

## Checklist working rules

The project follows `../docs/production-checklist.md`. Read it and the "Project profile" in `../docs/architecture.md` (§1a) first.

- **Evidence before PASS.** A test name, file path or metric. "The README says so" is not evidence.
- **One checklist step at a time.** Show the evidence for its "Done when" and wait for approval.
- **Read-only by default.** Change code only when the user says "build".
- **Unknown values stay unknown.** Write `TBD: owner?` and ask.
- **No fix without a failing test.**
- Update the verdict in `../docs/checklist-audit.md` in the same change that earns it.

## Definition of done

- [ ] `uv run ruff check .` is clean and the whole test suite passes, with no integration test skipped
- [ ] New behavior has tests, and a bug fix has a regression test
- [ ] An evaluation run was done if the change touches prompts, reading, parsing, rules or the schema, with counts in the pull request
- [ ] No evidence check, hard rule, approval step or tenant policy was weakened
- [ ] Migrations are included and reviewed
- [ ] API changes are reflected in `../docs/architecture.md` §12 and agreed with the frontend
- [ ] No secrets, document text or real data in logs, tests or commits
