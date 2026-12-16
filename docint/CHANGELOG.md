# Changelog

## v0.1.0 — 2026-12-15 (demo-complete)

### Added & Verified
- **Core invoice pipeline:** Presigned upload with SHA-256 deduplication and signed `ContentLength` (`P2.2`), OpenCV scan cleanup, digital PDF text layer + sandboxed `PaddleOCR`/`Tesseract` subprocess, schema-validated extraction (`InvoiceRaw`), line-level `[0, 1]` evidence binding, and LangGraph Postgres-checkpointed workflow.
- **Validation & BD-VAT pack:** Core rules (`V01`–`V20`, `C01`–`C02`) and Bangladesh VAT pack (`BDVatPack` `B01`–`B07`, Mushak 6.3, BDT), with `B01` buyer-BIN `25,000` BDT threshold kept `soft` and marked `UNVERIFIED` pending practitioner confirmation.
- **Human review & Upload flow:** React Review Queue with evidence overlays, optimistic locking (`409`), override reasons, `non_invoice` actions (**Reject** / **Treat as invoice and extract**), inline `PASSWORD_REQUIRED` PDF unlock, `GET /documents/{id}` polling (`2s`→`10s` backoff, `3m` cap, `3x` 5xx/network retries, `401` expiry message), `review_task_id` direct navigation, `Review now`, `Review all (n)` batch flow, `"Being reviewed by someone else"` claimed-task indicator, and role-gated review buttons.
- **Safety, governance & exports:** Tenant Row-Level Security (`0001_rls.sql`), append-only `audit_log` (including `document.reclassified`, `egress.real_data_sent`, `egress.released`), `EGRESS_BLOCKED` status (`0007_egress_blocked`) with config-gated admin release, `LLM_ALLOWED_HOSTS` / `TALLY_ALLOWED_HOSTS` egress guards, approved-only CSV/XLSX exports (formula-neutralized, `non_invoice` excluded), and transactional outbox publisher.
- **Tooling & demo:** `--profile demo` (`LLM_PROVIDER=fake`, `OCR_MODE=digital`, 18 synthetic samples only, non-root containers), `scripts/check.ps1`, `scripts/dev.ps1`, and `scripts/backup.ps1`.
