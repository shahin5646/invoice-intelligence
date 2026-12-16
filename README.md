# DocInt: invoice extraction with a human in the loop

DocInt reads invoices (PDFs, scans and phone photos) and turns them into **validated, structured data**. A person reviews anything doubtful, and **only approved invoices are exported** to CSV, Excel or an accounting import. The first tax pack is **Bangladesh VAT** (Mushak 6.3, BDT, 13-digit BIN).

Built with **LangGraph + LangChain**, **FastAPI**, **PostgreSQL**, **React** and OpenAI-compatible models. Status: **v0.1, demo-complete**. See [Honest scope](#honest-scope).

![DocInt Upload Workspace](Screenshots/landingpage.png)

---

## The problem

Accounts teams still retype invoice data into Excel or accounting software. It is slow, and a wrong total or VAT figure goes unnoticed until later. Fully automatic extraction is risky, because a model can read a number wrongly and sound sure about it.

## What DocInt does

```mermaid
flowchart LR
  A["Upload<br/>PDF, scan, photo"] --> B["Read<br/>text layer or OCR"]
  B --> C["Extract<br/>LLM into a fixed schema"]
  C --> D["Validate<br/>totals + VAT rules"]
  D --> E["Human review<br/>evidence boxes on the page"]
  E -->|approved only| F["CSV / Excel / Tally outbox"]
```

1. **Upload** one file or a batch. Duplicates are detected by file hash.
2. **Read** the text layer of a digital PDF, or run OCR on scans and photos.
3. **Extract** supplier, BIN, invoice number, date, line items, VAT and total into a strict schema. Each value is tied to where it appears on the page.
4. **Validate** with deterministic rules that do not use the model: totals add up, VAT matches the rate, BIN format, Mushak title, duplicate invoices.
5. **Review** in the browser, single or as a batch list. Reviewers approve, reject, or override a hard flag with a written reason. Duplicates need a second approver.
6. **Export** approved invoices only. Tally entries go through a transactional outbox, so each is sent once.

### Screenshots

| Stage | View |
|---|---|
| **1. Batch upload & live processing** | ![Batch Upload and Processing](Screenshots/batch_uploading_processing.png) |
| **2. Review queue & status filters** | ![Review Queue](Screenshots/Review_queue.png) |
| **3. Side-by-side field review & approval** | ![Approval Editorial View](Screenshots/approval_editorial_page.png) |
| **4. Full batch overview** | ![All Batches Overview](Screenshots/all.png) |

## Engineering decisions worth a look

- **A person approves; the model proposes.** Auto-approval is off. The batch list can approve clean rows, but never rows with hard flags or duplicates.
- **Rules are separate from the model.** BD-VAT rules are plain code with tests, so a wrong model answer is caught by something that cannot be talked out of it.
- **A fixed graph, not a free-roaming agent.** The steps are a LangGraph state machine with pause and resume for review, and retries with a dead-letter queue.
- **Real documents stay local by default.** An egress guard refuses to send any non-synthetic document to a remote model unless the owner allows that host. It fails closed and is tested.
- **Untrusted files are parsed in a sandbox.** PDF and image parsing run in a separate process, and a test enforces that the worker never imports those parsers.
- **Measured, not assumed.** The OCR engine was changed after a benchmark showed the original was slow in inference, not in start-up (see Results).
- **Honest numbers.** Every metric below says what it was measured on.

## Results

| What | Result | Measured on |
|---|---|---|
| Automated tests | 357 backend, 49 frontend, lint clean. They run with no network and no model. | local, `scripts/check.ps1` |
| OCR speed | **2.46 s/page** median (RapidOCR) vs **36.73 s/page** (PaddleOCR, PP-OCRv6 medium) | 21 real images and 1 scanned PDF, 3 warm repeats, i7-12700, English only |
| OCR text check | 58 of 59 critical values found in the OCR text | 15 dev invoices; **labels not yet hand-checked**; measures OCR, not extraction |
| End-to-end speed | **5.0 s** median, **7.4 s** p95 per document; 3 workers gave 2.35x faster wall time | 21 synthetic documents, real model |
| Extraction accuracy | **42 of 75 critical fields (56%)** in the first model comparison | 15 dev invoices of unknown source; labels unchecked; later fixes not re-measured on real invoices |
| Synthetic checks | 90/90 critical fields, 12/12 planted rule errors caught | generated data scored against itself; **not an accuracy claim** |

There is **no accuracy claim on real Bangladeshi invoices yet**. That is why the human review step exists.

## Honest scope

Not done or not tested:
- A 50-invoice real test set, and Bengali OCR (only English was measured).
- Export against a real TallyPrime install.
- Malware scanning beyond a built-in test signature. The ClamAV integration is tested with mocks only.
- Production-grade login. The current auth is for demo and development.
- Field confidence on the real-model path. Because it does not exist yet, row and bulk approve in the list work in demo mode only; real documents are reviewed one by one.
- Some BD-VAT details are marked unverified and need a VAT practitioner: the buyer-BIN rule, whether SD applies before VAT, and the fiscal-device QR format.

## Try it in 5 minutes

Needs Docker. The demo uses a fake model that recognises the 18 synthetic sample invoices, so it needs **no API key** and sends nothing anywhere. It shows a permanent DEMO banner.

```powershell
cd docint
docker compose --env-file .env.demo.example --profile demo up -d
```

Open http://localhost:5173. The admin password is generated on first start and printed once in the API log (see [docint/README.md](docint/README.md)). Upload the files in `data/samples/`, review them, approve, and export.

For development, run `scripts\dev.ps1`, and `scripts\check.ps1` for lint, tests and the evaluation gate.

## Tech stack

Python 3.14, FastAPI, LangGraph (Postgres checkpointer), LangChain structured output, Pydantic; PostgreSQL 16 (row-level security, job queue, outbox, audit log); SeaweedFS (S3-compatible); RapidOCR / ONNX Runtime with Tesseract and PaddleOCR fallbacks, OpenCV; React, TypeScript, Vite, Tailwind, Vitest.

## Repository layout

```
docint/
  backend/
    ocr_worker/ isolated OCR process
                API, LangGraph worker, rules, exports, tests, evals
  frontend/     React app
  data/samples/ 18 synthetic invoices + 3 scan PNGs (demo and tests)
  scripts/      dev, check, backup
```

## What is next

1. Replace the confidence rule with an evidence-based "clean" rule and measure its precision on labelled invoices.
2. Collect 50 permitted real invoices and 20 Bengali or bilingual ones, then measure real accuracy and Bengali OCR.
3. Test the export against a real TallyPrime.
4. Real authentication, retention rules and quotas for a hosted version.

## License and contact

License: not yet chosen (see [docint/LICENSE.TODO](docint/LICENSE.TODO)).  
Built by Shahin · [Portfolio](https://shahin-ai-engineer.vercel.app/) · Email: shahinok1912@gmail.com · [LinkedIn](https://linkedin.com/in/shahin-5646-diu)