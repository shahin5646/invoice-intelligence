from app.extraction.evidence import FieldEvidence, check_extraction_evidence
from app.extraction.schema_llm import InvoiceRaw
from app.prompts.loader import DEFAULT_INVOICE_PROMPT, build_extraction_messages
from app.reading.types import OcrDoc


async def extract_raw(model, messages: list) -> InvoiceRaw | None:
    """One format retry. None means send the document to review.
    Build the model with max_retries=0: the node's RetryPolicy owns network retries."""
    structured = model.with_structured_output(InvoiceRaw, include_raw=True)
    for _ in range(2):
        out = await structured.ainvoke(messages)
        if out["parsed"] is not None:
            return out["parsed"]
        messages = [*messages, ("user", f"Your reply did not match the schema: {out['parsing_error']}")]
    return None


async def extract_with_evidence(
    model, ocr: OcrDoc, prompt_version: str = DEFAULT_INVOICE_PROMPT
) -> tuple[InvoiceRaw | None, dict[str, FieldEvidence]]:
    """Run grounded extraction and verify every cited value against the OCR lines."""
    messages = build_extraction_messages(ocr.to_numbered_text(), version=prompt_version)
    inv = await extract_raw(model, messages)
    if inv is None:
        return None, {}
    return inv, check_extraction_evidence(inv, ocr)
