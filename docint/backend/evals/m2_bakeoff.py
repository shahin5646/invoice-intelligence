"""M2.6 dev-set bake-off: compare (a) PaddleOCR + text LLM candidates vs (b) vision LLM."""
import asyncio
import base64
import io
import json
import statistics
import sys
import time
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage
from PIL import Image
from run_eval import load as load_golden
from run_eval import score as score_predictions

from app.extraction.egress import require_remote_eval_approval
from app.extraction.evidence import check_extraction_evidence
from app.extraction.model import make_chat_model
from app.extraction.normalize import normalize_invoice
from app.extraction.schema_llm import InvoiceRaw
from app.prompts.loader import DEFAULT_INVOICE_PROMPT, build_extraction_messages, load_prompt
from app.reading.ocr import run_paddleocr
from app.reading.preprocess import cleanup_scan, load_image_pages
from app.reading.types import OcrDoc, OcrLine

BACKEND_DIR = Path(__file__).resolve().parents[1]
INBOX_DIR = BACKEND_DIR.parent / "data" / "inbox"
DEV_GOLDEN = BACKEND_DIR / "evals" / "private" / "dev_v0.jsonl"
RESULTS_DIR = BACKEND_DIR / "evals" / "results"


async def call_structured(model, messages) -> tuple[InvoiceRaw | None, dict]:
    structured = model.with_structured_output(InvoiceRaw, include_raw=True)
    usage = {"input_tokens": 0, "output_tokens": 0}
    for _ in range(2):
        out = await structured.ainvoke(messages)
        raw_msg = out.get("raw")
        if raw_msg is not None and getattr(raw_msg, "usage_metadata", None):
            um = raw_msg.usage_metadata
            usage["input_tokens"] += int(um.get("input_tokens", 0))
            usage["output_tokens"] += int(um.get("output_tokens", 0))
        if out["parsed"] is not None:
            return out["parsed"], usage
        messages = [*messages, ("user", f"Your reply did not match the schema: {out['parsing_error']}")]
    return None, usage


def to_eval_row(
    doc_id: str, inv: InvoiceRaw | None, ocr: OcrDoc | None, scenario: str
) -> tuple[dict, int, int]:
    if inv is None:
        return {"id": doc_id, "fields": {}, "line_items": [], "flagged": []}, 0, 0

    jurisdiction = "BD-VAT" if scenario.startswith("bd_") else "GENERIC"
    norm = normalize_invoice(inv, jurisdiction=jurisdiction)
    d = norm.invoice

    ev_total = 0
    ev_survived = 0
    flagged = set(norm.flags.keys())
    if ocr is not None:
        ev_map = check_extraction_evidence(inv, ocr)
        for path, fe in ev_map.items():
            if fe.value is not None and not path.startswith(("line_items[", "tax_lines[")):
                ev_total += 1
                if not fe.flags and fe.boxes:
                    ev_survived += 1
                elif fe.flags:
                    flagged.add(path)

    fields = {
        "supplier_name": d.supplier_name,
        "supplier_tax_id": d.supplier_tax_id,
        "invoice_number": d.invoice_number,
        "invoice_date": d.invoice_date.isoformat() if d.invoice_date else None,
        "currency": d.currency,
        "grand_total": f"{d.grand_total:.2f}" if d.grand_total is not None else None,
    }
    line_items = [
        {"description": it.description, "amount": f"{it.amount:.2f}" if it.amount is not None else None}
        for it in d.line_items
    ]
    row = {"id": doc_id, "fields": fields, "line_items": line_items, "flagged": sorted(flagged)}
    return row, ev_survived, ev_total


async def eval_text_model(model_id: str, rows: list[dict], ocrs: dict[str, OcrDoc]) -> dict:
    model = make_chat_model("openai", model_id, timeout=60.0)
    preds: dict[str, dict] = {}
    latencies: list[float] = []
    in_tok = out_tok = ev_ok = ev_all = 0

    for row in rows:
        doc_id = row["id"]
        ocr = ocrs[doc_id]
        msgs = build_extraction_messages(ocr.to_numbered_text(), version=DEFAULT_INVOICE_PROMPT)
        t0 = time.perf_counter()
        inv, usage = await call_structured(model, msgs)
        latencies.append(time.perf_counter() - t0)
        in_tok += usage["input_tokens"]
        out_tok += usage["output_tokens"]
        pred, s_ok, s_all = to_eval_row(doc_id, inv, ocr, row.get("scenario", ""))
        ev_ok += s_ok
        ev_all += s_all
        preds[doc_id] = pred

    pred_path = RESULTS_DIR / f"m2_6_{model_id.replace('/', '_')}.jsonl"
    pred_path.write_text("\n".join(json.dumps(preds[r["id"]]) for r in rows) + "\n", encoding="utf-8")
    golden = load_golden(DEV_GOLDEN)
    scored = score_predictions(golden, preds)
    lat_sorted = sorted(latencies)
    p95 = lat_sorted[min(len(lat_sorted) - 1, int(0.95 * len(lat_sorted)))]
    return {
        "mode": f"ocr+{model_id}",
        "scored": scored,
        "p95_s": round(p95, 2),
        "avg_s": round(statistics.mean(latencies), 2),
        "avg_in_tokens": round(in_tok / len(rows)),
        "avg_out_tokens": round(out_tok / len(rows)),
        "evidence_survival": f"{ev_ok}/{ev_all}",
        "pred_path": str(pred_path.name),
    }


async def eval_vision_model(model_id: str, rows: list[dict]) -> dict:
    model = make_chat_model("openai", model_id, timeout=60.0)
    _, sys_prompt = load_prompt(DEFAULT_INVOICE_PROMPT)
    preds: dict[str, dict] = {}
    latencies: list[float] = []
    in_tok = out_tok = 0

    for row in rows:
        doc_id = row["id"]
        img_path = INBOX_DIR / row["file"]
        with Image.open(img_path) as im:
            im_rgb = im.convert("RGB")
            im_rgb.thumbnail((1600, 1600))
            buf = io.BytesIO()
            im_rgb.save(buf, format="JPEG", quality=85)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        msgs = [
            SystemMessage(content=sys_prompt),
            HumanMessage(
                content=[
                    {"type": "text", "text": "Extract the invoice fields from this image."},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                ]
            ),
        ]
        t0 = time.perf_counter()
        inv, usage = await call_structured(model, msgs)
        latencies.append(time.perf_counter() - t0)
        in_tok += usage["input_tokens"]
        out_tok += usage["output_tokens"]
        pred, _, _ = to_eval_row(doc_id, inv, None, row.get("scenario", ""))
        preds[doc_id] = pred

    pred_path = RESULTS_DIR / f"m2_6_vision_{model_id.replace('/', '_')}.jsonl"
    pred_path.write_text("\n".join(json.dumps(preds[r["id"]]) for r in rows) + "\n", encoding="utf-8")
    golden = load_golden(DEV_GOLDEN)
    scored = score_predictions(golden, preds)
    lat_sorted = sorted(latencies)
    p95 = lat_sorted[min(len(lat_sorted) - 1, int(0.95 * len(lat_sorted)))]
    return {
        "mode": f"vision+{model_id}",
        "scored": scored,
        "p95_s": round(p95, 2),
        "avg_s": round(statistics.mean(latencies), 2),
        "avg_in_tokens": round(in_tok / len(rows)),
        "avg_out_tokens": round(out_tok / len(rows)),
        "evidence_survival": "0/0 (no OCR boxes)",
        "pred_path": str(pred_path.name),
    }


async def main() -> None:
    require_remote_eval_approval([INBOX_DIR, DEV_GOLDEN])
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(ln) for ln in DEV_GOLDEN.read_text(encoding="utf-8").splitlines() if ln.strip()]

    cache_path = RESULTS_DIR / "dev_ocr_cache.json"
    cached: dict[str, dict] = (
        json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.is_file() else {}
    )
    ocrs: dict[str, OcrDoc] = {}
    missing_rows = []
    for row in rows:
        doc_id = row["id"]
        if doc_id in cached:
            c = cached[doc_id]
            ocrs[doc_id] = OcrDoc(
                lines=[OcrLine(**{**ln, "bbox": tuple(ln["bbox"])}) for ln in c["lines"]],
                page_count=c["page_count"],
                source=c["source"],
            )
        else:
            missing_rows.append(row)

    t_ocr = time.perf_counter()
    for start in range(0, len(missing_rows), 5):
        chunk = missing_rows[start : start + 5]
        print(f"Running local PaddleOCR on {len(chunk)} dev invoices ({start + 1}..{start + len(chunk)})...")
        cleaned_pages = [cleanup_scan(load_image_pages(INBOX_DIR / r["file"])[0]) for r in chunk]
        batch_ocr = run_paddleocr(cleaned_pages, timeout_s=300.0)
        for page_idx, row in enumerate(chunk, start=1):
            page_lines = [
                OcrLine(
                    page=1,
                    line_id=f"p1.{k}",
                    text=ln.text,
                    bbox=ln.bbox,
                    conf=ln.conf,
                    source=ln.source,
                )
                for k, ln in enumerate((ln for ln in batch_ocr.lines if ln.page == page_idx), start=1)
            ]
            doc = OcrDoc(lines=page_lines, page_count=1, source=batch_ocr.source)
            ocrs[row["id"]] = doc
            cached[row["id"]] = {
                "page_count": doc.page_count,
                "source": doc.source,
                "lines": [
                    {
                        "page": ln.page,
                        "line_id": ln.line_id,
                        "text": ln.text,
                        "bbox": list(ln.bbox),
                        "conf": ln.conf,
                        "source": ln.source,
                    }
                    for ln in doc.lines
                ],
            }
        cache_path.write_text(json.dumps(cached, ensure_ascii=False), encoding="utf-8")
    ocr_total_s = round(time.perf_counter() - t_ocr, 2)
    print(f"OCR complete in {ocr_total_s}s")

    summaries = []
    for mid in ("gpt-5.4-nano", "gpt-5.4-mini-2026-03-17", "gpt-4o-mini"):
        print(f"Evaluating ocr+{mid}...")
        summaries.append(await eval_text_model(mid, rows, ocrs))

    print("Evaluating vision+gpt-5.4-mini-2026-03-17...")
    summaries.append(await eval_vision_model("gpt-5.4-mini-2026-03-17", rows))

    report = {
        "prompt_version": DEFAULT_INVOICE_PROMPT,
        "dataset": "evals/private/dev_v0.jsonl",
        "documents": len(rows),
        "ocr_total_s": ocr_total_s,
        "paddleocr_vl_note": "PaddleOCRVL requires extra paddlex[ocr] dependencies (DependencyError on init)",
        "results": summaries,
    }
    (RESULTS_DIR / "m2_6_bakeoff.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    asyncio.run(main(), loop_factory=loop_factory)
