# DocInt — Document Intelligence for Invoices

**Problem it solves:** Accounts teams still re-type invoice data into Excel or accounting software by hand, which is slow and error-prone. DocInt automates PDF and scan intake into schema-validated JSON, highlights source evidence on the page for human review, and exports only approved documents to CSV, styled Excel (`.xlsx`), and a transactional accounting outbox.

---

## How It Works (`Upload -> Read -> Extract -> Validate -> Review -> Export`)

1. **Ingest & deduplicate:** PDFs and scan images (`PDF`, `PNG`, `JPG`, `TIFF`, `WebP`) upload via presigned S3 URLs (`ContentLength`-signed) to SeaweedFS. Tenant-scoped SHA-256 deduplication skips duplicate files, and `POST /documents/{id}/complete` enforces size/page/pixel caps, antivirus checks (`basic` EICAR or `clamd`), and PDF password unlocking (`PASSWORD_REQUIRED`).
2. **Preprocess & read:** OpenCV cleans and deskews scan images (`cleanup_scan`). Digital PDFs read their embedded text layer (`pypdf` / `pdfplumber`) directly; scanned PDFs and photos run in an isolated OCR subprocess (`ocr_worker`) using **`RapidOCR` (`ONNXRuntime`)** for English (`2.46s/page` median) with `PaddleOCR` (`bn` fallback) and `Tesseract` fallback.
3. **Classify & schema extraction:** Documents are classified (`invoice`, `bank_statement`, `contract`, `non_invoice`), extracted via an OpenAI-compatible LLM into a strict `Pydantic` schema (`InvoiceRaw`) with `[0, 1]` bounding-box evidence citations (`EVIDENCE_MISMATCH` checks), and normalized across currencies, decimal dates (`V22` soft ambiguity flag on `GENERIC`), and tax rates.
4. **Deterministic validation:** Core rules (`V01`–`V22`, `C01`–`C02`, including `V14` business-key duplicate checks) and active jurisdiction rules (**`BD-VAT` `B01`–`B07`**, `GENERIC` fallback; `IN-GST` rules exist in code/unit tests and are not yet selected by `detect_jurisdiction`) run before review.
5. **Human-in-the-loop review:** Reviewers inspect flagged fields alongside highlighted bounding boxes in the React UI (single review, batch review at `/review?batch=ID`, level-2 approver routing on duplicate business keys, and `non_invoice` handling). Every extraction, correction, and decision is recorded in an append-only PostgreSQL `audit_log`.
6. **Approved-only export & accounting sync:** Only `APPROVED` documents export to formula-safe CSV and multi-sheet `.xlsx` (`Approved` summary with `#,##0.00` formatting, frozen header, auto-filter + `Line Items` sheet) and enqueue into an idempotent PostgreSQL transactional outbox (`TallyPrime` XML, `Zoho Books`, or dry-run).

---

## Architecture

```mermaid
flowchart LR
  UI["React UI (Upload / Review / Batch / Queue)"] --> API["FastAPI API"]
  UI -- "Presigned PUT (ContentLength signed)" --> S3["SeaweedFS (S3)"]
  API --> PG[("PostgreSQL 16 (RLS + Job Queue + Outbox + Checkpoints)")]
  W["LangGraph Worker"] --> PG
  W --> S3
  W --> OCR["ocr_worker (RapidOCR / PaddleOCR / Tesseract)"]
  W -- "Egress Guard (Q4)" --> LLM["OpenAI-Compatible LLM"]
  PUB["Outbox Publisher"] --> PG
  PUB -- "Allow-listed Sink" --> SINK["TallyPrime / Zoho Books / Dry-run"]
```

---

## Tech Stack

- **Backend & Workflow:** Python 3.14 (`backend`), FastAPI, LangGraph (PostgreSQL checkpointer), Pydantic, Psycopg 3
- **OCR & Vision Cleanup:** Isolated `ocr_worker` (Python 3.12/3.13) with `RapidOCR` (`ONNXRuntime`), `PaddleOCR` (`bn` fallback), `Tesseract` fallback, OpenCV, `pypdf` / `pdfplumber` / `pypdfium2`
- **Database & Storage:** PostgreSQL 16 (Row-Level Security, DB-backed job queue with `SKIP LOCKED`, transactional outbox, append-only `audit_log`), SeaweedFS (S3-compatible)
- **Frontend:** React, TypeScript, Vite, Tailwind CSS, Vitest, `oxlint`
- **Testing & CI:** Pytest (unit + Postgres/SeaweedFS integration), Vitest, Ruff, `oxlint`, GitHub Actions ([.github/workflows/ci.yml](.github/workflows/ci.yml))

---

## Quick Start

- **5-minute demo (no LLM API keys required):** Uses `LLM_PROVIDER=fake` and `OCR_MODE=digital` on the `18` synthetic samples in `docint/data/samples/`.
  ```bash
  cd docint
  cp .env.demo.example .env
  docker compose --profile demo up -d
  ```
- **Local dev & full guide:** See [docint/README.md](docint/README.md), [docint/CONTRIBUTING.md](docint/CONTRIBUTING.md), and [docint/SECURITY.md](docint/SECURITY.md).
- **Run full checks:**
  ```powershell
  cd docint
  .\scripts\check.ps1
  ```

---

## Measured Baseline & Honest Scope

- **Automated verification (`docint/scripts/check.ps1`):** `357` hermetic backend tests (`pytest -m "not injection"`), `49` frontend tests (`11` Vitest files, `0` `oxlint` warnings/errors), Ruff clean, and `90/90` critical fields + `12/12` rule-detection replay gate on synthetic fixtures.
- **OCR benchmark (`i7-12700`, `12` cores / `20` threads, `15.78 GB` RAM; `21` real images + `1` scanned PDF, `3` warm repeats):**
  - `RapidOCR` (`3.10.1` + `onnxruntime==1.32.0`): **`2.46s/page` median** (`1.50s–2.50s/page` warm), `8/8` critical-token recall on overlapping `dev_v0.jsonl` files and `58/59` (`98.3%`) across `15` unchecked `dev_v0.jsonl` files (vs `36.73s/page` median on `PaddleOCR` `PP-OCRv6_medium`).
- **Synthetic end-to-end timing (`21` synthetic docs = `18` PDFs + `3` scan PNGs, `gpt-5.4-mini-2026-03-17`, synthetic — not a resume accuracy metric):** `WORKER_SLOTS=1`: `5.00s` median / `7.41s` p95 (`113.6s` wall); `WORKER_SLOTS=3`: `48.39s` wall (`2.35x` speedup).
- **Not yet evaluated / out of scope for v0.1:** `50`-invoice real frozen test set, Bengali OCR (`bn`/`en+bn` is untested), live TallyPrime XML round-trip, live `clamd` malware daemon integration, and real-model confidence calibration for non-demo bulk approval.
