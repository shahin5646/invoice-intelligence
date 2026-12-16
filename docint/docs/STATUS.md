# DocInt Verification Status (`v0.1` demo-complete)

Honest accounting of what has been verified by real runs/tests, what has only been measured on synthetic/simulated data, and what has not been tested against real external systems.

## VERIFIED

| Capability | Evidence (Test / Run) |
|---|---|
| Backend lint (`ruff`) & full backend test suite | `docint/scripts/check.ps1`: `ruff check .` clean; `355 passed, 2 deselected` (`pytest -m "not injection"`) |
| Frontend lint, TypeScript build, & unit tests | `docint/scripts/check.ps1`: `oxlint` (`0` warnings/`0` errors), `tsc -b && vite build`, `vitest run` (`11` files, `49 passed`). Includes the 5 new tests: `ReviewPage.test.tsx` (`renders read-only view and hides decision buttons when task is already resolved`, `locks resolved task even when document status is still NEEDS_REVIEW`), `QueuePage.test.tsx` (`renders View (resolved) link for resolved tasks`), `Upload.test.tsx` (`preserves upload entries and polling across navigation inside UploadProvider`, `attaches beforeunload warning while uploads are in flight and removes it when finished`). |
| Pre-storage upload size enforcement (`P2.2`) | `tests/integration/test_upload_api.py::test_upload_live_seaweedfs` (signed `ContentLength` rejected by live SeaweedFS; `0` bytes stored) |
| Upload deduplication, SHA-256 mismatch, & PDF unlock | `tests/integration/test_upload_api.py`, `tests/unit/test_upload_storage.py`, `frontend/src/pages/Upload.test.tsx` |
| `review_task_id` & `review_task_claimed_by_other` on `GET /documents/{id}` | `tests/integration/test_upload_api.py::test_get_document_returns_review_task_id_only_when_needs_review_and_uploader_403` |
| Reclassify restricted to `NEEDS_REVIEW` + `document.reclassified` audit | `tests/integration/test_upload_api.py::test_reclassify_only_from_needs_review_and_writes_document_reclassified_audit` |
| Remote-LLM data-egress guard (`EGRESS_BLOCKED` & guarded release) | `tests/unit/test_egress_guard.py`, `tests/integration/test_egress_blocked_release.py` (includes forced-invoice non-synthetic doc check + malware `QUARANTINED`) |
| Tenant RLS isolation & cross-tenant rejection | `tests/integration/test_security.py`, `tests/integration/test_security_api.py`, `tests/integration/test_contract_security.py` |
| Schema migrations & rollback rehearsal (`0001`–`0009`) | `tests/integration/test_rollback_rehearsal.py`, `tests/integration/conftest.py` |
| Optimistic locking, `409` conflict, & atomic review decision | `tests/integration/test_review_api.py`, `frontend/src/components/review/DecisionBar.test.tsx` |
| Approved-only CSV/XLSX export & formula neutralization (`non_invoice` excluded) | `tests/integration/test_export_api.py`, `tests/unit/test_export_csv.py` |
| Outbox idempotency & crash-recovery publisher | `tests/integration/test_outbox_publisher.py`, `tests/integration/test_publisher_kill_mid_send.py` |
| Demo compose profile (`--profile demo`, non-root containers, fake model guard) | `tests/unit/test_demo_mode.py` + live Docker Compose `--profile demo` E2E run |
| Backup archive exclusion & data backup/restore | `scripts/backup.ps1` (excludes `.env`, `data/inbox`, `data/objects`, `evals/private`); `scripts/backup-data.ps1` verified DB + object restore with SHA-256 check |
| Batch review list, `finalizing_count` gating, & demo `skipped_demo` outbox | `tests/integration/test_batch_review_api.py`, `frontend/src/pages/BatchReview.test.tsx`, `frontend/src/pages/Upload.test.tsx`, plus fresh-start 18-sample `--profile demo` run |

## SYNTHETIC-ONLY (`NOT a resume number`)

| Metric | Measured Value | Dataset & Caveat |
|---|---|---|
| CI accuracy & rule-detection gate | `90/90 (100.0%)` critical fields; `12/12 (100.0%)` replay rules | `evals/gate.py` on `18` synthetic PDFs (`golden_v0.jsonl`) + `12` saved synthetic raw outputs (`tests/fixtures/live_raw/`) — **synthetic, NOT a resume number** |
| Batch throughput (`M7.5`) | `74,577.9 docs/hr` (`24.14s` for `500` docs) | `tests/integration/test_batch_500.py` — **queue + graph only, fake model and fake Tally server, NOT a resume number** |
| Repeat-vendor memory simulation (`M9.3`) | `24/30 (80.0%)` → `30/30 (100.0%)` | `evals/m9_3_vendor_memory_eval.py` (`6`-doc synthetic subset) — **synthetic, NOT a resume number** |
| Shadow auto-approval gate (`M9.4`) | `600` checks, `0` errors | `evals/m9_4_shadow_gate.py` (`640` simulated records) — **synthetic, NOT a resume number** |
| Contract lexical retrieval (`M10.2`, `M10.3`) | `Recall@10 = 1.0`, `P@1 = 1.0` | `evals/m10_2_retrieval_eval.py` (`30` synthetic clauses), `evals/m10_3_rerank_eval.py` (`40` synthetic clauses) — **lexical only, synthetic, NOT a resume number** |
| Browser review active time (`M5.6`) | `4.0s` median (`S09`/`S10`/`S11`/`S15`); `6s` with `Shwapno` | Builder reviewed `4` synthetic + `1` dev receipt, no manual baseline yet — **NOT a resume number until `M6.3`** |
| Synthetic E2E stage timing (`S01`–`S18` + `3` scan PNGs) | `WORKER_SLOTS=1`: `total` `5.001s` / `7.405s` (`wall=113.6s`); `WORKER_SLOTS=3`: `wall=48.39s` | `21` synthetic files (`18` PDFs + `3` PNGs), `gpt-5.4-mini-2026-03-17`, `i7-12700`, `Policy.escalation=False` — **synthetic, NOT a resume number** |

## NOT TESTED

| Area | Current State / Gap |
|---|---|
| Real TallyPrime integration (`M8.1`, `M8.4`) | **Not tested** against a real TallyPrime installation (only fake HTTP XML server used; `checklist-audit.md` `6.4`: `UNKNOWN`). |
| Live ClamAV (`clamd`) scanning (`P3.2`) | `compose.yaml` runs `clamd` (`clamav/clamav:1.4`) in `demo`/`prod`, and `complete_upload` calls `ClamdAntivirusScanner` when `ANTIVIRUS_MODE=clamd`; default is `ANTIVIRUS_MODE=basic` (EICAR test-signature check only). Automated tests cover `ClamdAntivirusScanner` with socket mocks and `basic` EICAR only — **not tested** live against `clamd`. |
| Production multi-user auth (`8.1`) | Hand-written HMAC-SHA256 bearer tokens (`routes_auth.py`) + `0006_auth_lifecycle` signup/reset tested locally; **not reviewed/hardened** with external OIDC/IdP for public deployment. |
| Bengali / bilingual OCR (`M11.1`–`M11.3`) | `OCR_LANG` plumbing tested with unit mocks; **not tested** on real Bengali/bilingual invoices (blocked on `20` real invoices + `Q4`). |
| Real-invoice accuracy beyond `15`-doc dev set | Only `42/75 (56.0%)` on `15` dev invoices of unknown source with unchecked labels (`M2.6`); `50`-invoice frozen test set (`M6.4`) **not run**. |
| `IN-GST` live pipeline routing | `IN-GST` rules exist (`app/rules/packs/in_gst.py`, unit-tested in `test_in_gst_pack.py`), **but `detect_jurisdiction` does not select them** (live pipeline routes to `BD-VAT` or `GENERIC` only). |
| Scanned-document OCR & end-to-end timing | OCR stage measured on `i7-12700` (`12` cores/`20` logical, `15.78 GB` RAM; `21` real images + `bench_scanned.pdf`, `3` warm repeats): `PaddleOCR` (`PP-OCRv6_medium`, `enable_mkldnn=False`) `median=36.73s/page`, `p95=121.01s/page` (`59/66` warm runs); `RapidOCR` (`3.10.1` + `onnxruntime==1.32.0`, now EN default in `ocr_worker/run_ocr.py`) `median=2.46s/page` (`p95=18.78s` file medians / `25.62s` all `66` runs; `1.50s–2.50s` warm sweep 3; `58/59` dev recall on `15` unchecked `dev_v0.jsonl` files). Full real-LLM end-to-end scanned timing beyond `read` remains unmeasured; `test_reading_ocr.py` passes (`5 passed in 5.23s`). |
| Semantic contract search | Lexical `HashedNgramEmbedder` + `LexicalReranker` only (`checklist-audit.md` `2.1`–`2.3`: `PARTIAL`); no real embedding model or real-contract eval. |
| BD-VAT `UNVERIFIED` rules | `B01` (`25,000` BDT buyer-BIN threshold, `severity="soft"`), `B04` (SD base before VAT), and `B07` (NBR fiscal-device QR payload format) — **awaiting VAT practitioner confirmation**. |
| Batch clean-row confidence threshold (`0.85`) & real-model confidence | **UNCALIBRATED** cutoff in `batch_helpers.py` (`LOW_CONFIDENCE_THRESHOLD = 0.85`); missing or null confidence is treated as not clean, and `BULK_APPROVE_ENABLED` defaults to `false` until calibrated on real labelled invoices. **Real-model path never produces a field confidence** (`services.py` `signals_json` has no `confidence` key; `12/12` `live_raw` replay fixtures have `lowest_field_confidence = None`). Demo fake model (`LLM_PROVIDER=fake`) emits fixed `0.95` (**demo data** only). Proposed (not built): derive a calibrated confidence from token logprobs + OCR line confidence + evidence/rule signals on the 15-doc dev and 50-doc test sets. |
