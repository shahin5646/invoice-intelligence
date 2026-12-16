# AGENTS.md

Behavioral guidelines to reduce common LLM coding mistakes, followed by the project rules for DocInt. Every coding agent reads this file first. It is deliberately short; details live in the files it points to.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them. Don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

*In DocInt:* a value written `TBD: owner?` or `ASSUMED (confirm)` is an open question, not a blank to fill. Never invent a model name, price, threshold, tax rule or vendor term.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

*In DocInt:* create files when a feature needs them, not in advance. Standard library first; ask before adding any dependency (policy in `backend/AGENTS.md` and `frontend/AGENTS.md`).

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it. Don't delete it.

When your changes create orphans:
- Remove imports, variables and functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: every changed line should trace directly to the user's request.

*In DocInt:* docs are edited the same way. `docs/client-brief.md` is read-only: never edit it and never contradict it. Record a conflict in `docs/industry-plan.md`, section "Open decisions".

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

*In DocInt:* the success criteria already exist. Every milestone in `docs/industry-plan.md` has a "Done when" line, and a change to prompts, reading, parsing, rules or the graph is verified by the tests and an evaluation run (`backend/evals/`).

**These guidelines are working if:** diffs have fewer unnecessary changes, fewer rewrites come from overcomplication, and clarifying questions come before implementation rather than after mistakes.

---

## The project

**DocInt** (Document Intelligence) reads scanned or digital invoices into validated JSON. A person reviews flagged fields against highlighted evidence on the page, and only approved documents are exported. The student edition covers tax invoices in 3 weeks; the industry edition adds contracts, bank statements, tenancy, email ingestion and accounting sync.

A wrong amount that reaches the books, or one client seeing another's invoice, is a product failure. Correctness comes before speed of delivery.

**Current state:** pre-build starter with a tested core (graph, job queue, schema, parsing, GSTIN check, scorer). There is no API server, OCR, model wiring or UI yet. `docs/checklist-audit.md` lists exactly what is proven.

## Read first, in this order

1. `docs/client-brief.md` (what the client needs; read-only)
2. `docs/architecture.md`, section 1a "Project profile" first, then the section for your task
3. `docs/production-checklist.md` (how work is checked and what counts as done)
4. `docs/industry-plan.md` (what to build next and its "Done when")

**Nested `AGENTS.md` files may not load automatically.** Before touching `backend/`, read `backend/AGENTS.md`. Before touching `frontend/`, read `frontend/AGENTS.md`. Do not repeat their rules here or from memory.

## Modes

- **Audit, review and planning are read-only.** Report what exists, what is missing and which milestone the project is on. Change nothing.
- **Change files only when the user says "build"** (or names the file and the change). Then work one step at a time: do the step, show the evidence for its "Done when", and wait for approval before the next.

## Rules that never bend

1. **Only an approved document is exported.** A rejected, unreviewed or quarantined document never leaves the system.
2. **Money is `Decimal` plus an ISO 4217 code**, never `float`. The original currency is never overwritten. An ambiguous symbol (`$`, `Rs`) never decides a currency on its own.
3. **Every extracted value cites the lines it came from.** An absent value is `null`. A value that cannot be matched to its evidence is flagged, never guessed or "corrected".
4. **Confidence comes from checks**, never from a score the model reports about itself.
5. **No real-document egress without `Q4` approval.** Remote LLM endpoints (outside `fake`, `localhost`, `127.0.0.1`, `::1`, or `LLM_ALLOWED_HOSTS`) block non-synthetic documents (`QUARANTINED`: `"remote model not approved for real data (Q4)"`) unless `ALLOW_REMOTE_LLM_ON_REAL_DATA=true` is explicitly set in `backend/.env` (default `false`). Non-local non-LLM services (such as `TALLY_URL`) require their host in their service allow-list (e.g. `TALLY_ALLOWED_HOSTS`). Any new code that sends document or clause text to a remote service must go through the egress guard (`app.extraction.egress`).
5. **Code decides, the model reads.** Routing and approval are code. The extraction call has no tools. Document text is untrusted data.
6. **The API never calls the graph.** It writes rows and jobs; workers run documents under a per-document lock.
7. **Auto-approval stays off** until the gate in `docs/architecture.md` section 15.1 is met and the user turns it on.
8. **Never edit the golden set, thresholds or tests to make a failing check pass.** If a test looks wrong, say so.
9. **Never log or commit** document text, real invoices, secrets or `.env` files.
10. **Never mark a requirement PASS, done or tested** without a test result, file path or metric. Use PASS, PARTIAL, FAIL, UNKNOWN or N/A.
11. **Unknowns stay unknown.** Write `TBD: owner?`. Search for `TBD` and `ASSUMED` to find open items.
12. **Reproduce before fixing.** Write a failing test, make one change, re-run it.
13. **If you cannot run a command** (no network, no keys, no Docker), say so. Do not claim it passed.

## Stack (locked unless the user changes it)

| Layer | Choice |
|---|---|
| Backend | Python 3.12+, LangChain 1.x (`init_chat_model`, `with_structured_output`), LangGraph 1.x, SQLAlchemy + Alembic, psycopg 3, `uv`; FastAPI (added in M4) |
| Frontend | Vite + React + TypeScript, Tailwind, shadcn/ui, `pnpm` only |
| Data | PostgreSQL 16 (app tables, job queue, checkpoints, audit; pgvector with `HashedNgramEmbedder` + `LexicalReranker` for contracts); S3-compatible store (SeaweedFS locally) |
| Reading | PDF text layer first; OpenCV clean-up; PaddleOCR with Tesseract as fallback; a vision model as a compared alternative (M1, M2) |
| Models | OpenAI chat models through `langchain-openai` (decided). Model name TBD: owner?, picked by the bake-off |
| Evaluation and traces | Standard-library scorer in `backend/evals/`; tracing tool TBD: owner? (Langfuse or LangSmith) |
| Hosting | TBD: owner? |

No Celery, Redis, Instructor, separate vector database or agent loop. Not using `create_agent` is deliberate: the steps are fixed (`docs/architecture.md` D1). Don't propose alternatives without a stated reason. `docs/spec-coverage.md` maps the original idea note to this repo.

## Repo layout

```text
docint/
├── AGENTS.md              this file
├── README.md
├── compose.yaml           local Postgres and S3-compatible store (SeaweedFS locally)
├── .agents/rules/         pointers that load the nested rules
├── data/                  make_samples.py; inbox/ and samples/ are gitignored
├── docs/                  brief, architecture, plan, checklist, audit, rule detail, guides/
├── backend/               graph, queue, extraction, rules, migrations, evals, tests  (see backend/AGENTS.md)
└── frontend/              React review app, not scaffolded yet  (see frontend/AGENTS.md)
```

## Where to look

| Task | Read |
|---|---|
| Any backend change | `backend/AGENTS.md`, then the matching section of `docs/backend-rules-detail.md`, then the section of `docs/architecture.md` it names |
| Any frontend change | `frontend/AGENTS.md`, `docs/frontend-rules-detail.md`, and `docs/architecture.md` sections 8.2 and 12 |
| Graph, queue, resume, retries | `docs/architecture.md` sections 5 and 13 |
| Extraction, currencies, rules | `docs/architecture.md` sections 6 and 7 |
| Access control, privacy, injection | `docs/architecture.md` section 14 |
| What to build next, how it is proved | `docs/industry-plan.md` |
| Is a requirement done? | `docs/production-checklist.md`, `docs/checklist-audit.md` |
| Evaluation | `backend/evals/datasets/golden_v0.md` and `docs/architecture.md` section 15 |
| Does the repo follow the original idea note? | `docs/spec-coverage.md` |

## Asking versus acting

Ask first when a request has more than one reasonable reading, touches access control, approval, money parsing, prompts or the golden set, adds a dependency, or conflicts with the client brief. Otherwise state your assumption in one line and proceed.
