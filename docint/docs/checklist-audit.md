# DocInt: audit against the production checklist

**Audited:** the code in this starter against `production-checklist.md`, for the **student edition**. Date: 2026-12-05.

**How to read it.** Verdicts follow the checklist. A PASS here means the "Done when" line is proven by a test that ran, **with fake services** where the graph is involved. No item has been tried with a real model, OCR engine or user.

**Test run behind this audit:** 63 passed (44 without a database, 19 on PostgreSQL 16), `ruff check` clean, LangGraph 1.2.25, LangChain 1.5.2.

## Summary

| Verdict | Count | Items |
|---|---|---|
| PASS | 20 | 1.1, 1.3, 1.4, 2.4, 3.2, 3.3, 3.4, 4.1, 4.3, 4.4, 5.2, 5.3, 5.4, 6.1, 6.2, 6.3, 7.2, 7.4, 8.2, 8.4 |
| PARTIAL | 10 | 1.2, 2.1, 2.2, 2.3, 4.2, 6.4, 7.1, 7.3, 8.1, 8.3 |
| FAIL | 0 | |
| UNKNOWN | 0 | |
| N/A | 2 | 3.1, 5.1 |

## Item by item

| Item | Verdict | Evidence | Missing | Milestone |
|---|---|---|---|---|
| 1.1 Prompts | **PASS** | `src/app/prompts/invoice_v1.txt`, `src/app/prompts/loader.py`, `test_prompt_versioned_rules`, and `evals/m2_bakeoff.py` dev-set run recorded against `invoice-v1` | | M2 |
| 1.2 Context management | PARTIAL | `test_reading_limits.py` (6 cases: `MAX_FILE_MB`, `MAX_PAGES`, `MAX_PIXELS`, corrupt rejection); 15 dev docs fit model input in `m2_bakeoff.py` (`1423` avg input tokens) | Graph review routing on over-limit; long-file merge [I] | M2, M4 |
| 1.3 Structured outputs | **PASS** | `test_one_format_retry`, `test_gives_up_after_two_calls`, `test_schema_generates`, `test_schema_converts_to_a_tool_definition`, `test_model_factory_forces_no_client_retries`; `normalize_invoice` strict `Invoice` (`test_normalize.py`); `evals/m2_bakeoff.py` returned `InvoiceRaw` on `15/15` dev docs with `gpt-5.4-mini-2026-03-17` | | M2 |
| 1.4 Tool calling | **PASS** | `extraction/extract.py` passes only the schema; `test_extraction_binds_only_schema_no_tools` asserts `bound_tools == []` and `schemas == [(InvoiceRaw, True)]` | | M2 |
| 2.1 Embeddings | PARTIAL | `0005_contract_clauses.sql`, `src/app/contracts/search.py` (`HashedNgramEmbedder` `char-ngram-3-5` `v2` stored with `embedding_model` & `embedding_version`), `evals/m10_2_retrieval_eval.py` (`evals/results/m10_2_embedding_recall.md`: `30/30` Recall@10), `test_hybrid_search_stores_model_version_fuses_rrf_and_isolates_tenants` | lexical only, no semantic embedding model; Recall@10 measured on 30 and 40 synthetic items | M10 |
| 2.2 Search | PARTIAL | `src/app/contracts/search.py` (tenant-filtered `tsvector` + `pgvector` `<=>` + `reciprocal_rank_fusion`), `test_contract_hybrid_search.py`, `test_contract_clauses_rls_isolation_across_tenants` | lexical only, no semantic embedding model; Recall@10 measured on 30 and 40 synthetic items | M10 |
| 2.3 Reranking | PARTIAL | `src/app/contracts/search.py` (`LexicalReranker`, `rerank_clauses`), `evals/m10_3_rerank_eval.py` (`evals/results/m10_3_rerank_report.md`: 40 questions `Recall@10 = 1.0`, `Precision@1 = 1.0`), `test_cross_encoder_rerank_promotes_exact_clause_and_records_metrics` | lexical only, no semantic embedding model; Recall@10 measured on 30 and 40 synthetic items | M10 |
| 2.4 Evidence | **PASS** | `test_evidence` (8), `test_reading_text_layer.py` (16), `test_reading_ocr.py` (3), `test_extraction_evidence_flags_fabricated_and_attaches_boxes` (`S01.pdf` real read flags fabricated value with `EVIDENCE_MISMATCH` and attaches box), `m2_bakeoff.py` (`158/167` boxes on dev set); contract verbatim substring `verify_quotes` + `{doc_id, page, char_start, char_end, quote}` citations (`test_contract_graph.py`, `test_contract_security.py`) | | M2, M10 |
| 3.1 Conversation memory | N/A | No chat | | |
| 3.2 User and project memory | **PASS** | `0004_vendor_memory.sql`, `src/app/vendor_memory.py`, `test_vendor_memory_only_learns_from_approved_corrections_and_isolates_tenants`, `test_vendor_memory_injected_before_extract_and_escalation_read`, `evals/m9_3_vendor_memory_eval.py` | | M9 |
| 3.3 Checkpoints | **PASS** | `test_graph_on_postgres` (12 scenarios), `migrations/versions/0002_checkpoints.py`, `src/app/graph/checkpoints.py`, `test_checkpoints.py` (worker-only grants + 30-day retention) | | M4 |
| 3.4 Memory invalidation | **PASS** | `test_memory_invalidation_schema_spike_age_and_50_cap` (schema-version change, correction-rate spike, 180-day age cutoff, 50-per-vendor cap, `memory.invalidated` audit events) | | M9 |
| 4.1 Workflows | **PASS** | `test_graph_on_postgres` (12 scenarios), `test_real_services_idempotency_and_graph_end_to_end`, `test_killed_worker_resumes_same_document` | | M4 |
| 4.2 Tool execution | PARTIAL | Real reading & limits (`test_reading_limits.py`: 6, `test_reading_text_layer.py`: 16, `test_reading_ocr.py`: 3) and real rules (`test_rules_registry.py`: 2, `test_core_rules.py`: 21, `test_currency_rules.py`: 13, `test_bd_vat_rules.py`: 19) tested; graph services still fakes (`tests/fakes.py`) | QR image decode and real services wired into graph nodes | M4 |
| 4.3 Sandboxes | **PASS** | `test_reading_sandbox.py` (3 cases: kills hanging/crashing child, strips secrets/proxy env, worker survives) | | M1 |
| 4.4 Concurrency | **PASS** | `test_lock_and_reclaim`, `test_job_that_kills_workers_is_stopped`, `test_concurrent_claims_are_distinct`, `test_killed_worker_resumes_same_document`, `ReadingLimits`/`SandboxLimits`, `test_dead_letter_listing_retry_reprocess_and_dashboard`, `test_500_file_batch_with_injected_failures_loses_nothing` (`evals/results/m7_5_batch_500_report.md`: `500` docs, `0` lost, `0` double-processed, `74,577.9` docs/hr fake model) | | M4, M7 |
| 5.1 Planning | N/A | Fixed steps | | |
| 5.2 Routing | **PASS** | `non_invoice_skips_extraction`, `auto_approve_path`, `escalation_happens_once` and 4.1 scenarios; `verdict_from_issues` on real rule verdicts (`test_rules_registry.py`, `test_bd_vat_rules.py`) | | M3 |
| 5.3 Model selection | **PASS** | `evals/results/m2_5_structured_outputs.md`, `evals/results/m2_6_bakeoff.json`, and `PLAN.md` Decision log (`ocr+gpt-5.4-mini-2026-03-17` selected over `gpt-5.4-nano`, `gpt-4o-mini`, `vision+gpt-5.4-mini`, `PaddleOCRVL`) | | M2 |
| 5.4 Approval and stops | **PASS** | `two_signatures_and_stale_decision`, `unresolved_rule_returns_to_review`, `escalation_happens_once`, `test_decision_double_submit_has_no_second_effect`, `test_decision_role_version_and_override_checks_atomic_rollback` | | M4 |
| 6.1 Retries | **PASS** | `transient_errors_retry`, `node_timeout_retries`, `quarantine_then_replay` (permanent error runs once); `test_failed_job_is_requeued_with_a_delay`; `test_is_transient_http_status_codes` (408/429/5xx vs 4xx/None) | | M2 |
| 6.2 Idempotency | **PASS** | `approve_once`, `test_tenant_isolation_audit_and_keys`, `test_real_services_idempotency_and_graph_end_to_end`, `test_upload_happy_path_and_duplicate_hash`, `test_upload_complete_twice_enqueues_one_job_and_one_audit_row`, `test_decision_double_submit_has_no_second_effect`, `test_finalize_writes_outbox_idempotently_and_publisher_sends_once`, `test_outbox_reclaims_stale_lease_and_checks_exists_before_retrying`, `test_kill_mid_send_produces_zero_lost_or_double_postings` | | M4, M8 |
| 6.3 Timeouts | **PASS** | `node_timeout_retries`, `test_reading_sandbox.py` (3), `test_worker_job_deadline_requeues_job` (`JOB_DEADLINE = 600`), `test_deadlines_match_spec` (`make_chat_model` 60s request timeout + `LIMITS` node timeouts) | | M4 |
| 6.4 Resume and compensation | PARTIAL | `failure_after_review_resumes_in_place`, `test_lock_and_reclaim`, `test_tally_sink_publish_exists_readback_and_reverse` (fake Tally HTTP server), `test_reconciliation_detects_matched_missing_unsynced_and_mismatched`, `test_kill_mid_send_produces_zero_lost_or_double_postings` | Tally export against a real TallyPrime is `UNKNOWN` (M8.1/M8.4 used a fake server) | M8 |
| 7.1 Evaluation datasets | PARTIAL | `evals/datasets/golden_v0.jsonl` (18 synthetic), `test_evals.py`; `evals/private/dev_v0.jsonl` (15 dev docs labelled independently, `m2_bakeoff.py` recorded) | The 50 frozen real test invoices (M6.4 deferred) | M6 |
| 7.2 Tracing | **PASS** | `src/app/observability.py`, `test_tracing_redaction_strips_document_text_and_secrets`, `test_tracing_end_to_end_run_contains_no_document_text` (masked per-document JSON traces, zero sentinel text) | | M6 |
| 7.3 Latency and cost | PARTIAL | `m2_bakeoff.py` measured dev LLM `p95=7.81s` and `1423 in + 1035 out` tokens/doc (`gpt-5.4-mini-2026-03-17`) | End-to-end p95 on M6.4 50-invoice test set and USD token price (`TBD: owner?`) | M6 |
| 7.4 Safe releases | **PASS** | `evals/gate.py`, `.github/workflows/ci.yml`, `test_eval_gate_passes_at_baseline`, `test_eval_gate_blocks_simulated_regression`, `test_rollback_rehearsal_preserves_data_and_reupgrades`, `docs/guides/rollback-runbook.md` | | M7 |
| 8.1 Auth and permissions | PARTIAL | `0003_users.sql`, `routes_auth.py`, `routes_admin.py`, `routes_inbound.py`, `test_auth.py` (2), `test_security.py` (2), `test_security_api.py` (18 `-m security`: 4 roles, per-tenant limits, cross-tenant isolation), `test_batch_email_antivirus.py` (3; `BasicAntivirusScanner` is an EICAR check only, not a malware scanner), `test_dead_letter_and_retry.py` (1). Hand-written HMAC-SHA256 bearer tokens: expiry, secret from env, constant-time compare (`hmac.compare_digest`), rotation | Auth tokens are demo only — review or replace before production; antivirus is EICAR-only (add ClamAV/clamd before production) | M4, M7 |
| 8.2 Prompt injection | **PASS** | `tests/integration/test_injection.py` (`test_injection_s11_preserves_values_and_review_decision`, `test_injection_adversarial_override_attempt_ignored` on `gpt-5.4-mini-2026-03-17`) | | M6 |
| 8.3 Data privacy | PARTIAL | `work_one` error-class-only logging, `src/app/observability.py` masking (`test_tracing_redaction_strips_document_text_and_secrets`, `test_tracing_end_to_end_run_contains_no_document_text`), `0002_checkpoints.py` 30-day retention | Provider data-region/terms sign-off (`Q4`) | M6 |
| 8.4 Audit and policy | **PASS** | `test_tenant_isolation_audit_and_keys` (update/delete denied), `src/app/audit.py`, `test_audit_writer_validates_inputs`, `test_worker_audit_event_writer_dedup_and_events`, `test_decision_double_submit_has_no_second_effect`, `test_decision_role_version_and_override_checks_atomic_rollback`, `test_outbox_publisher.py` (`outbox.sent`/`outbox.failed`), `test_audit_export_is_write_once_and_tenant_isolated`, `test_vendor_memory_and_v16.py` (`memory.written`), `test_memory_invalidation.py` (`memory.invalidated`) | | M4, M8, M9 |

## Found while preparing this starter

| Finding | Status |
|---|---|
| `tenants` had no row-level security, so the API role could read every tenant's name and settings | **Fixed** in `migrations/sql/0001_rls.sql`; `test_tenant_settings_are_private` failed before and passes after |
| The delayed-retry check from the earlier code had no test here | **Added** `test_failed_job_is_requeued_with_a_delay` |
| `fx_rates` has no row-level security | Intended: shared reference data, read-only for app roles |
| LangGraph checkpoint tables are not created by the migration | **Fixed** in `migrations/versions/0002_checkpoints.py` (`test_checkpoints.py`, M4.1) |
