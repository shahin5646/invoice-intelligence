# Spec coverage: the idea note against this repo

Every line of the original idea note ("Document Intelligence: Invoice and Contract Extraction"), with where this repo handles it. Checked 2026-12-12.

**Status words.** *Built* means code exists and a named test passes (graph steps use fake services). *Designed* means it is in `architecture.md` only. *Planned Mx* means a milestone in `industry-plan.md`. *Changed* means the repo does it differently on purpose, with the reason.

## 1. The pipeline (six steps and the diagram)

| Spec | Status | Where |
|---|---|---|
| 1. Upload or email; file hash checked so duplicates are skipped | Hash and unique `(tenant, sha256)`: **Built** (`test_tenant_isolation_audit_and_keys`). Upload API: Planned M4. Email: Planned M7 | `0001_schema.sql`, architecture §4, §9 |
| 2. OpenCV clean-up and straighten | Planned M1 | plan M1 |
| 2. Classify: invoice, statement, contract | `classify` node: **Built** with a fake; real classifier Planned M2 (statements and contracts M10) | `graph/builder.py` |
| 3. OCR (PaddleOCR or Tesseract) or a vision LLM | Planned M1; the choice between text and vision is a measured bake-off in M2 | plan M1, M2; architecture §6.2 |
| 4. LLM fills a Pydantic schema | Schema and one format retry: **Built** with a fake model (`test_extract.py`). Model factory on LangChain: **Built** (`test_model_factory_*`). Real model call: Planned M0 | `extraction/` |
| 5. Rules: line items add up, GSTIN valid | GSTIN format and check digit: **Built** (`test_gstin.py`). Totals rule V09 and the rest: Planned M3 | `rules/gstin.py`, architecture §7 |
| 6. Low-confidence fields to review | Pause, resume, reject, two signatures: **Built** (`test_graph.py`, on Postgres too). Per-field flags from rules: Planned M3. Review screen: Planned M5 | `graph/`, `frontend/AGENTS.md` |
| 6. Approved documents sync once | Planned M8 (outbox table exists); CSV export M5 | architecture §13.3 |
| Diagram: Dedup + queue, "Hash, retry, DLQ" | Queue, retries with growing delay, `dead` status: **Built** (`test_queue.py`). Operator view to list and re-queue dead jobs: Planned M7 | `jobs/jobqueue.py` |
| Diagram: Review queue, low-confidence only | Table and graph pause: **Built**; list API Planned M4 | `review_tasks` |
| Diagram: Object storage, PostgreSQL with audit log | Postgres, insert-only audit table: **Built** (update and delete denied). MinIO in `compose.yaml`, no code yet (M4). Code that writes audit events: Planned M4 | |
| Diagram: Accounting system (external) | Planned M8 | |

## 2. Tech stack table

| Spec | Status | Note |
|---|---|---|
| Python, FastAPI | Python **Built**; FastAPI Planned M4 | |
| OpenCV | Planned M1 | |
| PaddleOCR, Tesseract | Planned M1 | |
| GPT-4o, Claude, Gemini vision | **Changed** to OpenAI chat models (your choice). `langchain-openai` installed; factory **Built** (`test_openai_model_builds_without_network`, no real call). Model name TBD: owner? | Bake-off in M2; Claude or Gemini remain possible by adding their package |
| Pydantic + Instructor | Pydantic **Built**; Instructor **Changed** to LangChain `with_structured_output` | You asked for LangChain; one library fewer. Open decision Q1 |
| Celery + Redis | **Changed** to a Postgres `jobs` table with a per-document lock | Jobs commit with the business data, so none are lost; architecture D5. Open decision Q1 |
| PostgreSQL | **Built** | |
| AWS S3 | S3-compatible storage; MinIO locally | Code Planned M4 |
| React review UI | Planned M5; rules in `frontend/AGENTS.md` | |

## 3. Student edition

| Spec | Status |
|---|---|
| Upload (PDF or phone photo) | Planned M4, M5 |
| OCR or vision LLM | Planned M1, M2 |
| Schema extraction | Schema **Built**; real extraction Planned M2 |
| Validation rules | Planned M3 |
| Review screen highlighting each field on the image | Planned M5 (evidence ids and boxes: M1, M2) |
| Export to CSV or Excel | Planned M5 (CSV first; Excel is the first cut) |
| Field accuracy on 50 hand-labelled invoices | Scorer and template **Built**; labelling and the run are Planned M6 |
| Skip: email, contracts, ERP | Skipped; they are M7 to M10 |
| 3 weeks | M0 to M6; sizes add up to more than 15 days, so the plan lists what to cut |

## 4. Industry edition

| Spec | Status |
|---|---|
| Email and API ingestion | Planned M7 (API upload M4) |
| Batch jobs of hundreds of files | Planned M7 |
| Retries with exponential backoff | **Built** (graph `RetryPolicy`; queue delay doubles each attempt: `test_failed_job_is_requeued_with_a_delay`) |
| Dead-letter queue | Status **Built**; operator list and re-queue Planned M7 |
| Content-hash deduplication | **Built** |
| Duplicate-invoice fraud checks | Business-key guard written by `finalize`: **Built** (duplicate key rejected; `duplicate_goes_to_approver` scenario). Rule V14: Planned M3 |
| Append-only audit of every extraction and correction | Table and permissions **Built**; writers Planned M4 |
| Outbox to Tally, Zoho Books, ERP, "exactly once" | Table **Built**; publisher Planned M8. Delivery is at-least-once to a receiver that detects repeats; "exactly once" end to end is not possible, so the docs say so |
| Contract analysis, risky clauses with citations | Planned M10 |
| Corrections as few-shot examples per vendor | Planned M9 |
| Evaluation: review time and throughput | Planned M6 (review time) and M7 (documents per hour) |

## 5. Resume bullets

Each bullet needs a number this repo can produce. The plan's section 1 lists them with the milestone that measures each. The "X min to Y s" bullet needs a manual-typing baseline, added to M6 in this revision.

## 6. The 2026 approach: what was checked

| Topic | Finding | Effect |
|---|---|---|
| LangChain 1.x | `langchain` 1.x is slimmed to agents, models, messages, tools; older chains moved to `langchain-classic`; provider packages are installed directly; `init_chat_model` is the provider-neutral constructor ([migration guide](https://docs.langchain.com/oss/python/migrate/langchain-v1), stored copy dated 2026-10-28) | `langchain==1.5.2` added; `extraction/model.py` uses `init_chat_model`; nothing from `langchain-classic` |
| `create_agent` | Replaces `langgraph.prebuilt.create_react_agent` | **Not used on purpose**: the steps are fixed and approval is code (architecture D1). It could be considered for contract Q&A in M10 |
| Structured output | For direct model use the docs point to `with_structured_output`; `ProviderStrategy` and `ToolStrategy` belong to `create_agent` ([guide](https://docs.langchain.com/oss/python/langchain/structured-output)) | Kept `with_structured_output(InvoiceRaw, include_raw=True)` |
| Schema on real providers | Offline, in a scratch environment with no network and dummy keys: bound on the OpenAI, Anthropic and Google LangChain classes with `max_retries=0`; OpenAI's strict-schema conversion accepted `InvoiceRaw` (all fields required, no extra properties). No real call was made | Recorded in the audit, item 1.3 |
| LangGraph | 1.2.25 locked. 1.3.2 was published 2026-12-10, younger than the 7-day rule | Upgrade only after the full graph suite passes on Postgres |
| PaddleOCR | 3.x line (3.8.0 on PyPI, 2026-12-03). Its [wiki](https://github.com/PaddlePaddle/PaddleOCR/wiki) (stored copy, older than PyPI) lists PP-OCRv6, PP-StructureV3 and PaddleOCR-VL and Python 3.8 to 3.12 | M1 checks Python support and compares PaddleOCR-VL; OCR runs in its own killable process |
| Vision LLM instead of OCR | **Not assumed.** Page images to a vision model is a legitimate reader, but boxes are weaker (architecture D2) | M2 measures it on the dev set instead of choosing by reputation |

## 7. Is LangGraph needed?

Not strictly. The steps are fixed, and a status column in `documents` plus the `jobs` table could drive them. LangGraph earns its place for three things:

1. **A pause that lasts hours or days** at the review step, then resumes exactly where it stopped (`interrupt()` and a Postgres checkpoint).
2. **Resuming in place** after a crash or failure that happens after a person has already reviewed, so their work is not lost.
3. **Per-node retry and timeout policies** in one table.

The repo has 12 graph scenarios proving these (`test_graph.py`, on Postgres too). Without LangGraph you would write and test that state machine by hand. A linear student version with no pause could be a plain function. You asked for LangGraph, and the review pause is a good use of it, so it stays. LangChain (models and structured output) is the part the pipeline cannot do without; LangGraph is the part that could be replaced.

## 8. Still to do

Everything marked Planned. The largest unknowns are the ones only real documents answer: reading accuracy on phone photos, model cost per document, and whether auto-approval can ever be turned on (`architecture.md` §15.1).
