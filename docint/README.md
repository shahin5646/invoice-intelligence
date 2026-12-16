# DocInt: Document Intelligence (`v0.1` demo-complete)

DocInt reads invoices into schema-validated JSON, highlights evidence boxes beside flagged fields for human review, and exports **only approved** documents to CSV, Excel (`.xlsx`), or an accounting outbox. Built with FastAPI, PostgreSQL 16 (with Row-Level Security), SeaweedFS (S3-compatible object store), LangGraph, LangChain, and React + Vite + TypeScript.

> [!NOTE]
> **State:** `v0.1` demo-complete. Synthetic-sample workflows, database migrations, RLS, egress guards, and unit/integration suites are verified. Real-invoice accuracy beyond the `15`-doc dev baseline (`42/75`), real TallyPrime, live ClamAV, Bengali OCR, and production multi-user auth are **not yet verified** — see [docs/STATUS.md](docs/STATUS.md).

---

## 5-minute demo start (no LLM API keys required)

Run the self-contained demo stack (Postgres, SeaweedFS, API, worker, publisher, and React UI):

```bash
cp .env.demo.example .env   # or export POSTGRES_PASSWORD, S3_ACCESS_KEY, S3_SECRET_KEY, AUTH_SECRET
docker compose --profile demo up -d
```

- **18-samples-only limit:** Demo mode sets `LLM_PROVIDER=fake` and `OCR_MODE=digital` (text-layer PDFs only) and recognizes only the 18 synthetic samples (`S01`–`S18` in `data/samples/`). Any other file is quarantined with `"demo supports the sample files only"`.
- **Walkthrough (BDT `S05` & BD-VAT `S16`–`S18`):**
  1. Check the one-time generated admin password in `docker compose logs api`.
  2. Open `http://127.0.0.1:5173/login` and sign in as `admin`.
  3. Upload `data/samples/S05.pdf` (and optionally `S01.pdf`), wait for status polling to reach `NEEDS_REVIEW`, and click **Review now** (or **Review all (n)** for batches).
  4. Approve and export CSV/Excel from the Review Queue.
  5. To inspect BD-VAT flags, upload `S16.pdf` (`B01` invalid 13-digit BIN), `S17.pdf` (`B02` missing Mushak 6.3 title), or `S18.pdf` (`B03` VAT calculation mismatch).
- **Permanent banner:** The UI displays a permanent `DEMO MODE` banner whenever `/healthz` reports `demo_fake_model: true`.

---

## Local development start

On Windows PowerShell (with Docker Desktop running):

```powershell
# 1. Align .env and backend/.env (change AUTH_PASSWORD from placeholder)
.\scripts\dev.ps1
```

Or manually:

```bash
# 1. Start Postgres 16 + SeaweedFS
cp .env.example .env
docker compose up -d postgres seaweedfs

# 2. Backend setup, migrations, and bucket init
cd backend
cp .env.example .env
uv sync
uv run --env-file .env alembic upgrade head
uv run --env-file .env python -m app.storage

# 3. Run API, worker, and publisher (separate terminals from backend/)
uv run --env-file .env python -m app.api.main
uv run --env-file .env python -m app.jobs.worker
uv run --env-file .env python -m app.jobs.publisher

# 4. Run frontend (from frontend/)
cd ../frontend
cp .env.example .env
pnpm install
pnpm dev
```

If an existing `pgdata` volume uses an older `postgres` password, `POSTGRES_PASSWORD` in `.env` will not overwrite it; reset local volumes with `docker compose down -v` or update the role password in Postgres.

**OCR worker & first-run cache:** English scans default to `RapidOCR` (`ONNXRuntime` CPU) inside `ocr_worker`, while Bengali (`bn` / `en+bn`) falls back to `PaddleOCR`. The first `PaddleOCR` run downloads model weights into the local cache and can exceed the 120s OCR test timeout; pre-warm once before running `scripts/check.ps1`:

```bash
cd backend
uv run pytest tests/unit/test_reading_ocr.py -v
```

Note: scanned documents are read one at a time; a batch of N scans takes about N times the per-file read time.

---

## Pipeline flow (`upload -> review -> export`)

1. **Register & upload:** `POST /documents` computes/checks SHA-256 deduplication (tenant-scoped), issues a presigned `PUT` signed with `ContentLength`, and `POST /documents/{id}/complete` verifies SHA-256, size, malware scan, and PDF password lock (`PASSWORD_REQUIRED` unlocks via `POST /documents/{id}/password`).
2. **Preprocess & read:** Enforces file/page/pixel caps, deskews/cleans scans (`OpenCV`), extracts digital PDF text layers (`pypdf`/`pdfplumber`) or falls back to sandboxed `PaddleOCR`/`Tesseract`.
3. **Classify & extract:** Classifies (`invoice`, `bank_statement`, `contract`, `non_invoice`), runs schema extraction (`InvoiceRaw`), normalizes currencies/dates/tax rates, and binds line-level `[0, 1]` evidence boxes (`EVIDENCE_MISMATCH` on mismatch).
4. **Validate:** Runs core rules (`V01`–`V20`, `C01`–`C02`) and active jurisdiction pack (`BD-VAT` `B01`–`B07`, `GENERIC` fallback).
5. **Human review:** Upload page polls `GET /documents/{id}` (2s→10s backoff, 3m cap) and opens `/review/{taskId}` via `Review now` or `Review all (n)` (`non_invoice` offers **Reject** or **Treat as invoice and extract**).
6. **Approve & export:** Approved invoices are written to `invoice_keys` (business-key duplicate protection), queued in the transactional `outbox`, and exported via `GET /exports/csv` and `GET /exports/xlsx` (formula-neutralized).

---

## Architecture

```mermaid
flowchart LR
  UI["React UI (Upload / Review / Queue)"] --> API["FastAPI API"]
  UI -- "Presigned PUT (ContentLength signed)" --> S3["SeaweedFS (S3)"]
  API --> PG[("PostgreSQL 16 (RLS + Outbox + Checkpoints)")]
  W["LangGraph Worker"] --> PG
  W --> S3
  W --> OCR["ocr_worker (RapidOCR / PaddleOCR / Tesseract)"]
  W -- "Egress Guard (Q4)" --> LLM["Chat Model (fake / local / allow-listed)"]
  PUB["Outbox Publisher"] --> PG
  PUB -- "Allow-listed TALLY_URL" --> SINK["TallyPrime / Zoho / Dry-run"]
```

---

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `postgresql://postgres:postgres@localhost:5432/docint` | Postgres connection (direct/session) |
| `TEST_DATABASE_URL` | `postgresql://postgres:postgres@localhost:5432/postgres` | Superuser DB URL for integration tests |
| `S3_ENDPOINT_URL` / `S3_PUBLIC_ENDPOINT_URL` | `http://localhost:8333` | Internal & browser-presigned SeaweedFS endpoints |
| `S3_BUCKET` / `S3_ACCESS_KEY` / `S3_SECRET_KEY` | `docint` / `docintadmin` | Object store bucket & credentials |
| `LLM_PROVIDER` / `LLM_MODEL` | `openai` / `""` | Chat model provider (`fake` allowed only when `ENVIRONMENT=demo`) |
| `OPENAI_BASE_URL` / `OPENAI_API_KEY` | `""` | OpenAI-compatible endpoint and key |
| `ALLOW_REMOTE_LLM_ON_REAL_DATA` | `false` | Must be `true` (or host in `LLM_ALLOWED_HOSTS`) to send non-synthetic docs to a remote LLM |
| `LLM_ALLOWED_HOSTS` / `TALLY_ALLOWED_HOSTS` | `""` | Comma-separated approved remote hostnames/IPs |
| `OCR_MODE` / `OCR_LANG` | `auto` / `en` | `digital` (demo) or `auto`; OCR language (`OCR_ENGINE=paddle` forces PaddleOCR for EN) |
| `ANTIVIRUS_MODE` | `basic` | `basic` (EICAR test-signature check only) or `clamd` (`compose.yaml` runs `clamd` in `demo`/`prod`; upload `complete` calls `ClamdAntivirusScanner` only when `ANTIVIRUS_MODE=clamd`, tested with socket mocks only) |
| `AUTH_SECRET` / `AUTH_PASSWORD` | `""` | HMAC-SHA256 signing secret (`>=32` chars outside demo) & seed password |
| `MAX_FILE_MB` / `MAX_PAGES` | `10` / `5` | Upload byte and PDF page limits |
| `BULK_APPROVE_ENABLED` | `false` (`true` in demo) | Enables `"Approve selected"` bulk approval of clean rows (uses **UNCALIBRATED** `0.85` confidence threshold; missing/null confidence is not clean) |
| `MAX_FILES_PER_BATCH` | `50` | Maximum files accepted per `upload_batch_id` |
| `TALLY_URL` | `http://localhost:9000` | TallyPrime XML-over-HTTP endpoint |

---

## Security & data-egress guard

- **Default:** Remote LLM endpoints are **blocked** for any non-synthetic document (`ALLOW_REMOTE_LLM_ON_REAL_DATA=false`). Non-synthetic documents routed to a remote endpoint transition to `EGRESS_BLOCKED` and cannot be released until the endpoint is local, listed in `LLM_ALLOWED_HOSTS`, or `ALLOW_REMOTE_LLM_ON_REAL_DATA=true` is set; release writes an `egress.released` audit event with actor and `endpoint_host` only.
- See [SECURITY.md](SECURITY.md) before sending any real documents.

---

## Known limitations

- **Accuracy on real invoices:** Only `42/75` (`56.0%`) critical fields was measured on `15` dev invoices (`M2.6`); the `50`-invoice frozen test set (`M6.4`) and `20`-invoice Bengali set (`M11.1`–`M11.3`) are not yet run.
- **Unverified BD-VAT rules:** `B01` buyer-BIN `25,000` BDT threshold (`severity="soft"`), `B04` SD base, and `B07` NBR fiscal-device QR payload await VAT practitioner confirmation (`docs/STATUS.md`).
- **Real-model batch/bulk approve unavailable:** On the real-model path no field confidence exists yet, so list-level and bulk approve are available in demo only; every real document is reviewed in the detail page.
- **Stubbed/untested integrations:** Real TallyPrime (`M8` used fake server), live ClamAV (`compose.yaml` runs `clamd` in `demo`/`prod` and `complete_upload` calls `ClamdAntivirusScanner` when `ANTIVIRUS_MODE=clamd`, but only `ClamdAntivirusScanner` socket mocks and EICAR `basic` mode are tested), production OIDC/session auth (`8.1`), and Bengali OCR (`M11.1`) are not verified against production systems.
- **Measured OCR latency (`i7-12700`, `12` cores / `20` logical processors, `15.78 GB` RAM; `21` real images + `1` scanned PDF `bench_scanned.pdf`, `3` warm repeats):**
  - `PaddleOCR` (`PP-OCRv6_medium`, `MAX_OCR_SIDE=1800`, `DPI=200`, `enable_mkldnn=False`): `median=36.73s/page`, `p95=121.01s/page` across `59/66` warm runs (`min=16.35s`, `max=142.29s`).
  - `RapidOCR` (`3.10.1` `Apache-2.0` + `onnxruntime==1.32.0` `MIT`, default EN engine in `ocr_worker`): `median=2.46s/page` (`p95=18.78s` file medians / `25.62s` all `66` runs; `1.50s–2.50s/page` in warm sweep 3); critical-token recall `8/8` on overlapping `dev_v0.jsonl` files (`DEV02`–`DEV03`) and `58/59` (`98.3%`) across all `15` `dev_v0.jsonl` files (unchecked); `char_sim_mean=0.7644` vs `PaddleOCR`. Bengali (`bn`/`en+bn`) OCR is untested.
  - **Synthetic end-to-end stage timing (`18` synthetic PDFs + `3` synthetic scan PNGs = `21` docs, `gpt-5.4-mini-2026-03-17`, synthetic — NOT a resume number):** `WORKER_SLOTS=1` `wall=113.6s` (`preprocess` `0.346s`/`0.370s`, `read` `0.621s`/`2.172s`, `classify` `0.010s`/`0.015s`, `extract` `3.980s`/`4.581s`, `validate` `0.008s`/`0.011s`, `total` `5.001s`/`7.405s` `p50`/`p95`); `WORKER_SLOTS=3` `wall=48.39s` (`total` `4.993s`/`15.258s`).
  - scanned documents are read one at a time; a batch of N scans takes about N times the per-file read time.
- **Lexical contract search:** `HashedNgramEmbedder` and `LexicalReranker` are lexical only (no semantic embedding model).
- **Uncalibrated batch confidence threshold & demo data:** The batch clean-row confidence cutoff (`0.85` in `batch_helpers.py`) is **UNCALIBRATED** against real labelled invoices; missing or null field confidence is treated as not clean. On the **demo fake model** (`LLM_PROVIDER=fake`), fixed synthetic field confidences (`0.95`, marked `demo_data: true`) are emitted for **demo data** only; real models currently do not emit field confidence.
- **No git repository or licence yet:** See [LICENSE.TODO](LICENSE.TODO) and `OWNER TODO` in [PLAN.md](PLAN.md).
