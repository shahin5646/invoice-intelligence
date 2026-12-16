# DocInt: Combined Problems & Proposed Solutions

This document consolidates the root causes observed across the backend worker logs, Postgres `documents` / `jobs` tables, and frontend React code — **ordered as Problems first, followed by Proposed Solutions**.

---

## Part 1 — Problems Identified (Observed Evidence)

### 1. Slow Processing Time (~3–4 minutes per scanned/image document)
- **Double subprocess cold-start on every file:**
  `read_document_sandboxed` (`backend/src/app/reading/sandbox.py`) spawns a fresh Python subprocess (`app.reading._sandbox_entry`), which then calls `run_paddleocr` (`backend/src/app/reading/ocr.py`), spawning a **second** fresh Python subprocess (`ocr_worker/run_ocr.py`). Every single image pays full Python + `paddlepaddle` + `paddlex` import and disk model-loading overhead (~20–40s per page on CPU; measured `40.94s` on `batch1-0058.jpg` standalone).
- **Lock contention burns LangGraph's node timeout:**
  In `GraphServices.read` (`backend/src/app/graph/services.py`), OCR is serialized behind `asyncio.Semaphore(1)` (`_ocr_sem`), while `worker_slots = 2` lets two jobs enter `read` simultaneously:
  - In the observed worker log (`23:30:11`–`23:49:21`):
    - `job 19` and `job 20` both started at `23:30:11` and finished `preprocess` at `23:30:13` / `23:30:14`.
    - `job 20` sat blocked waiting on `_ocr_sem` **while LangGraph's `TimeoutPolicy(run_timeout=240.0)` clock for `job 20`'s `read` node was already ticking**.
    - At `23:34:16` (240.0s after `23:30:14`) — and again at `23:42:20` for `job 22`/`job 24` — the waiting slot threw `NodeTimeoutError: Node 'read' exceeded its run timeout of 240.000s` and had to retry.
  - Observed job durations in `worker`: `181s` (`job 19`), `238s` (`job 21`), `241s` (`job 22`), `238s` (`job 24`), `240s` (`job 25`).
- **Hard-rule escalation is OFF by default:**
  `Policy.escalation` defaults to `False` (`backend/src/app/graph/builder.py`) and `worker.py` does not enable it (`Policy(auto_approve=cfg.auto_approve)`), so hard flags do **not** currently trigger a second `escalate_read` LLM call.

### 2. Batch Uploads of Multiple Files Are Marked `QUARANTINED`
- **Every quarantined batch file failed inside `read_document_sandboxed`:**
  Observed failures in the `documents` table:
  1. `read: SandboxError('timeout: process killed after 120.0s')` / `180.0s` (`batch1-0005`, `batch1-0006`, `batch1-0048`, `batch1-0057`, `batch1-0058`, `batch1-0066`, `batch1-0071`, `batch1-0072`) — caused by the slow cold-start + CPU contention exceeding `SandboxLimits.timeout_s` (`180.0s`).
  2. `read: SandboxError('crash: sandboxed process exited with code 3221225786: ')` (`batch1-0049`, `batch1-0062`) — Windows exit code `0xC000013A` (`STATUS_CONTROL_C_EXIT`) when a running subprocess is terminated mid-OCR.
- **No retry on `SandboxError` timeouts:**
  `QUARANTINE_ON_FAILURE` in `backend/src/app/graph/builder.py` includes `"read"`, and `is_transient(...)` does **not** include `SandboxError("timeout", ...)`. As a result, a transient OCR timeout immediately marks the document `QUARANTINED` (the same status used for malware/corrupt files) instead of retrying or surfacing a recoverable timeout status.

### 3. Already-Approved Items Prompt for Approve / Reject Again Upon Review
- **`Review.tsx` ignores `task.status === 'resolved'`:**
  In `frontend/src/pages/Review.tsx`, `<ReviewForm />` and `<DecisionBar />` render unconditionally whenever `isNonInvoice` is `false` — even when `task.status === 'resolved'` and `task.document.status === 'APPROVED'` (for example, when opening a resolved task from `Queue.tsx` via the **Resolved** or **All** filter in `TaskTable.tsx`, or via a direct `/review/:taskId` URL).
- **Failure only happens after clicking Approve/Reject:**
  `POST /review-tasks/{id}/decision` (`backend/src/app/api/routes_review.py`) returns `409 Version conflict or task already resolved` only *after* the reviewer submits a decision, rather than the UI locking into read-only mode.
- *(Note on `V14` duplicates:)* A level-1 approval on a `V14` duplicate intentionally routes to a level-2 approver task (`round=2`, `level=2`), which legitimately requires a second sign-off by an `approver` user.

### 4. Upload Processes Vanish When Navigating Away from `/upload`
- **Ephemeral component-local state:**
  In `frontend/src/pages/Upload.tsx`, `stagedFiles`, `uploads`, `batchId`, `timersRef`, and the `runUpload` / `uploadSingleFile` loop (`registerDocument` → `PUT` to SeaweedFS → `completeDocument` → status polling) live strictly inside `UploadPage` React state.
- **Unmount stops pending transfers and hides active progress:**
  Navigating to `/queue`, `/review`, or `/admin/queues` unmounts `UploadPage`, clears `timersRef`, sets `mountedRef.current = false`, and discards the in-memory `uploads` list. Files that already completed `POST /documents/{id}/complete` continue in the backend worker, but queued browser `PUT` uploads and UI progress tracking disappear.

---

## Part 2 — Proposed Solutions (Prioritized)

### Priority 1 — Fix OCR Speed & Batch Quarantine Failures
1. **Replace per-document `ocr_worker` subprocesses with a persistent warm OCR worker/daemon:**
   - Start `ocr_worker` once alongside the worker (via a persistent local stdio process or localhost HTTP service inside `ocr_worker`) so `PaddleOCR` loads `PP-OCR` models **once** at startup instead of on every document.
   - This eliminates the ~20–40s per-file cold-start and removes the double subprocess spawn (`_sandbox_entry` → `ocr_worker`).
2. **Set `WORKER_SLOTS=1` for CPU-only local runs (or move `_ocr_sem` outside `read`'s `TimeoutPolicy`):**
   - Setting `WORKER_SLOTS=1` in `backend/.env` stops a second job from claiming work and burning its `240s` LangGraph `read` timeout while blocked on `_ocr_sem`.
   - Alternatively, acquire `_ocr_sem` *before* starting the `240s` per-attempt timeout (or run a dedicated `ocr` queue), and only use `worker_slots > 1` when OCR runs on GPU or via a fast warm service.
3. **Separate transient OCR timeouts from security `QUARANTINED`:**
   - Add `SandboxError` with `code == "timeout"` to `is_transient(...)` in `backend/src/app/graph/builder.py` so timeouts retry cleanly up to `LIMITS["read"]`.
   - Use a distinct non-malware status/message (e.g., `OCR_TIMEOUT` / `FAILED`) instead of `QUARANTINED` when OCR exhausts retries, reserving `QUARANTINED` for antivirus/corrupt-file/hash-mismatch failures.
4. **Further optimize image OCR on CPU:**
   - Keep `MAX_OCR_SIDE` downscaling (e.g., `1400–1600px` on the long edge) and evaluate lighter mobile `PaddleOCR` models or `Tesseract` fast-path for clean high-contrast scans.

### Priority 2 — Lock Already-Resolved Tasks in the Review UI
1. **Make `Review.tsx` read-only when resolved:**
   - Check `const isResolved = task.status === 'resolved' || task.document.status === 'APPROVED' || task.document.status === 'REJECTED'`.
   - When `isResolved` is `true`, hide `<DecisionBar />`, disable field editing in `ReviewForm`, and display a clear status banner (e.g., `"Already approved"` / `"Already rejected"` with `resolved_at` and `decision`).
2. **Clarify `Queue.tsx` / `TaskTable.tsx`:**
   - Change the action label on resolved rows from `"Open review"` to `"View (resolved)"` so reviewers immediately see it is read-only.

### Priority 3 — Keep Uploads Running Across Navigation
1. **Lift upload manager state to `App.tsx` context/provider:**
   - Move `stagedFiles`, `uploads`, active XHR/fetch `PUT` concurrency (`max 3`), and batch polling (`GET /batches/{id}`) into an `UploadProvider` mounted above `<Routes>` in `frontend/src/App.tsx`.
   - Persist the active `batchId` in `sessionStorage` so navigating away from `/upload` and returning (or opening `/review?batch=ID`) preserves the upload list, continues remaining `PUT` transfers in the background, and keeps progress visible (e.g., via a compact header indicator `"Uploading 3/10..."`).
