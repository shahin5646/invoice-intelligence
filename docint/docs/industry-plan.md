# DocInt: build plan

This plan turns the student and industry editions into milestones, each with a check that can fail and a number you can put on a resume. It builds on `architecture.md`, which describes the system; this file says what to build, in what order, and how to prove it.

## 1. What "done" proves

| Criterion (from the idea note) | Built in | Evidence you record |
|---|---|---|
| Scan or PDF to schema-validated JSON | M1, M2 | Per-field exact-match counts on the dev set |
| Rules check every extracted value | M3 | Each rule's pass and fail cases; planted samples caught |
| Review screen highlights each field on the image | M5 | Median active seconds per document |
| CSV or Excel export | M5 | A rejected document never appears; formula cells neutralised |
| Field accuracy on 50 hand-labelled invoices | M6 | The report, with counts |
| Retries, dead jobs, deduplication | M4, M7 | Batch run with injected failures loses nothing |
| Append-only audit of every extraction and correction | M4, M7 | Audit rows for each event; update and delete denied |
| Approved documents reach accounting once | M8 | Killing the publisher causes no lost or double posting |
| Corrections improve each vendor | M9 | Accuracy on repeat vendors, with and without memory |
| Contract risky clauses with citations | M10 | Recall at 10; every quote verified against the source |

Resume bullets the finished project can honestly support (fill in measured values only):

- Built a LangGraph document-extraction app that turns invoices into validated JSON with evidence boxes; **X%** critical-field accuracy (**a of b**) on **N** hand-labelled invoices.
- Cut review time per invoice from **X minutes** (typed by hand) to **Y seconds** (reviewed), median of **N** documents.
- Processed **N** documents per hour in batch (at most **a/day** at that rate) with injected failures and **0** lost or double-processed.

## 2. Decisions made for you

Change any of them and the plan adjusts.

| Decision | Choice | Why |
|---|---|---|
| Orchestration | Fixed LangGraph `StateGraph` per document | Steps are known; auditable and testable |
| Queue | `jobs` table in Postgres with a per-document lock | No Celery or Redis; jobs commit with business data. The idea note lists Celery and Redis: see open decision Q1 |
| Models | OpenAI chat models through LangChain 1.x `init_chat_model` and `langchain-openai` | Your choice. The model is picked by the bake-off in M2; switching provider later is a setting plus another LangChain package |
| Structured output | LangChain `with_structured_output` | Replaces Instructor from the idea note; one less library |
| Reading | Text layer first, OCR only when needed | Cheaper and exact for digital PDFs |
| Evidence | The model cites OCR line ids | Boxes come from OCR, and the match is checkable |
| Confidence | From checks only | Model self-scores are uncalibrated |
| First tax pack | India GST, `ASSUMED (confirm)` | The idea note is about GST invoices. Choose BD-VAT if your invoices are from Bangladesh |
| Language | English first; Bengali in M11 | Needs its own OCR bake-off |
| Review | Every document in the student edition | Auto-approval needs evidence that does not exist yet |

## 3. Milestones

Sizes are rough for one person working full time: **S** about 1–2 days, **M** 3–5 days. M0 to M6 are the student edition. Their sizes add up to 13 to 23 working days plus labelling, against a 3-week (15-day) target, so expect to cut (section 5). Re-estimate after M1.

### Student edition

**Week 1**

**M0: Thin slice and baseline (S)**
- Already here: graph, queue, schema, tables, parsing, synthetic samples, scorer.
- Add: CI (lint, tests with a Postgres service), a script that reads one synthetic text-layer PDF, calls a real model through `extract_raw`, and writes predictions.
- Needs an OpenAI API key with a spending limit, and a model name (Q2).
- *Done when:* the scorer prints per-field counts for S01–S15 and CI is green on a clean checkout.

**M1: Reading (M)**
- Text layer with line ids and boxes; rasterise and clean up scans with OpenCV (deskew, contrast); PaddleOCR with Tesseract as fallback; limits on size and pages; parsing in a killable process.
- Check the PDF library's licence first. Check which Python versions PaddleOCR supports; run it in its own killable process if it lags the backend's Python.
- *Done when:* every sample produces numbered lines with boxes inside 0 to 1; a rotated photo of a printed sample is read; an oversize file and a corrupt file are rejected with a reason.

**M2: Extraction and normalisation (S to M)**
- Versioned prompt, document text marked untrusted, evidence check per field, currency resolution, date and amount normalisation into a strict `Invoice` model.
- **Reading bake-off on the dev set:** (a) text layer or OCR text to the model, (b) page images to a vision model, (c) PaddleOCR-VL as the reader. Candidate OpenAI models to compare (ids from [OpenAI's model list](https://developers.openai.com/api/docs/models), checked 2026-12-12, confirm before use): `gpt-6.2-sol`, `gpt-6.1-terra`, `gpt-6-luna`, and `gpt-6.2-astra` as the accuracy ceiling. Whether each supports Structured Outputs through LangChain is not confirmed; test it first. Compare accuracy, cost and whether evidence boxes survive (`architecture.md` D2). The idea note says "OCR or a vision LLM"; this decides which.
- Label the 15 dev invoices; start the 50 test invoices (use `backend/evals/datasets/test_v0.template.jsonl`).
- *Done when:* a dev-set baseline is recorded with model, prompt version and cost per document; ambiguous currency and date cases are flagged in tests.

**Week 2**

**M3: Rules (S to M)**
- Rule registry; core rules, currency rules C01–C05 and the IN-GST pack (`architecture.md` §7).
- *Done when:* each rule has pass and fail cases, and S09, S10 and S15 raise exactly V09, V02 and V21. S12 raises V14 once a first copy is approved.

**M4: Services, worker and review API (M)**
- Real implementations of the graph's services (`preprocess`, `read`, `classify`, `extract`, `validate`, `escalate_read`, `create_review_task`, `load_outcome`, `finalize`, `reject`, `quarantine`); worker process; checkpoint tables created in a migration and granted to the worker role; upload with server-side hash; FastAPI; one login; decision transaction.
- *Done when:* a killed worker resumes the same document; a rejected invoice is never exportable; a double submit has no second effect; the decision, audit rows and resume job are proven to commit together.

**Week 3**

**M5: Review screen and export (M)**
- Upload, queue, review with highlights, keyboard flow, CSV and Excel export of approved documents.
- *Done when:* the UI tests in `frontend/AGENTS.md` pass and review seconds are recorded.

**M6: Evaluation and demo (S, plus labelling)**
- **Manual baseline:** time yourself typing 10 of the invoices into a spreadsheet; that is the "X minutes" for the resume bullet. Review seconds are measured on the same documents.
- Finish the 50 test invoices, freeze them, run once, publish counts; prompt-injection cases against the real model; tracing with masked data; README and demo.
- *Done when:* the results table is in the README with model, prompt version, date and counts. **Student exit.**

### Industry edition

**M7: Tenancy and reliability (M)**
- Login users per role, roles in the app, per-tenant limits, batch upload, email intake with sender checks, antivirus, queue and failure dashboards.
- **Dead-letter queue:** jobs with status `dead` are listed with their error and can be re-queued by an operator. Throughput is measured as documents per hour on the batch, with the model provider's rate limit noted.
- *Done when:* a 500-file batch with injected failures loses nothing, dead jobs can be listed and re-queued, documents per hour is recorded, and isolation tests cover every new table and endpoint.

**M8: Outbox and first sink (M)**
- Publisher with leases, `exists(key)` before retrying an unknown outcome, reconciliation, write-once audit export.
- *Done when:* killing the publisher mid-send causes no lost or double posting against the sink's test environment.

**M9: Vendor memory and the auto-approval gate (M)**
- LangGraph Store keyed by tenant and vendor, invalidation rules, escalation read, shadow auto-approval.
- *Done when:* about 600 would-be auto-approvals have been checked with zero errors (`architecture.md` §15.1). Until then auto-approval stays off.

**M10: Contracts and bank statements (M to L)**
- Clause segmentation, verified quotes, risk rules, hybrid search with reranking; running-balance rule V18.
- *Done when:* recall at 10 is recorded before and after reranking, and every reported quote is a substring of its source.

**M11: Bengali and BD-VAT (M)**
- OCR bake-off on 20 real documents, BD-VAT pack, confirmed with a VAT practitioner.
- *Done when:* the Bengali path has its own test set and results. Do this earlier if your first users are in Bangladesh.

## 4. How numbers are measured

- Exact match per field after normalisation, reported as **a of b** and a percentage.
- A document with no prediction counts as wrong.
- Line-item F1 on description plus amount.
- Share of fields flagged, and error rate among **unflagged** fields.
- Synthetic samples are for building only. Reported numbers come from the frozen real test set.
- Record model, prompt version, schema version, date and cost next to every number.

## 5. Order, cuts and risks

Cut in this order if the student edition slips:

1. Excel export (keep CSV)
2. Soft GST rules
3. Phone-photo cleanup (accept digital PDFs and flat scans only, and say so)

Never cut: the review step, the evidence check, the duplicate guard, the frozen test set.

| Risk | Mitigation |
|---|---|
| Cannot collect 65 usable invoices in time | Start collecting in week 1; report the number you have |
| OCR quality on photos | Capture guidance in the UI; flag low-confidence pages |
| Model cost | Text-layer path, call limit per document, provider cap |
| LangGraph upgrades | Pinned versions; graph suite on Postgres before any bump |

## 6. Other files this plan updates

| File | When |
|---|---|
| `checklist-audit.md` | Every milestone, with evidence |
| `architecture.md` | When a decision changes |
| `backend/AGENTS.md` "Commands" | When an entry point appears |
| `checklist-apply-log.md` | When the docs set changes |

## 7. Open decisions

| # | Question | Needed by | Default until answered |
|---|---|---|---|
| Q1 | The idea note names Celery, Redis and Instructor. Keep them? | M4 | No (section 2) |
| Q2 | OpenAI model and monthly budget (provider decided: OpenAI) | M0 | Model TBD: owner?; budget TBD: owner? |
| Q3 | First tax pack: India GST or Bangladesh VAT? | M3 | India GST, `ASSUMED (confirm)` |
| Q4 | May document text and images go to OpenAI, under which terms and data region? | Before real data | TBD: owner? Synthetic data only |
| Q5 | Where do the 65 evaluation invoices come from? | Week 1 | TBD: owner? |
| Q6 | Single login enough for the student edition? | M4 | Yes, `ASSUMED (confirm)` |
| Q7 | First accounting target: Tally or Zoho Books? | M8 | TBD: owner? |
| Q8 | Hosting | M6 | TBD: owner? |
| Q9 | Tracing tool: Langfuse or LangSmith? | M6 | TBD: owner? |
