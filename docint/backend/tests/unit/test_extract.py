import asyncio

from app.extraction.extract import extract_raw
from app.extraction.schema_llm import InvoiceRaw


class Model:
    def __init__(self, replies):
        self.replies, self.calls = replies, 0

    def with_structured_output(self, schema, include_raw):
        return self

    async def ainvoke(self, messages):
        self.calls += 1
        return {"parsed": self.replies.pop(0), "parsing_error": "x", "raw": None}


def test_one_format_retry():
    model = Model([None, "ok"])
    assert asyncio.run(extract_raw(model, [])) == "ok" and model.calls == 2


def test_gives_up_after_two_calls():
    model = Model([None, None])
    assert asyncio.run(extract_raw(model, [])) is None and model.calls == 2


def test_schema_generates():
    assert "grand_total" in InvoiceRaw.model_json_schema()["properties"]


def test_model_factory_forces_no_client_retries(monkeypatch):
    from app.extraction import model as factory
    seen = {}
    monkeypatch.setattr(factory, "init_chat_model", lambda name, **kw: seen.update(name=name, **kw) or "m")
    assert factory.make_chat_model("openai", "some-model", timeout=30) == "m"
    assert seen == {"name": "some-model", "model_provider": "openai", "max_retries": 0, "timeout": 30}


def test_model_factory_needs_a_choice():
    import pytest

    from app.extraction.model import make_chat_model
    with pytest.raises(RuntimeError):
        make_chat_model("", "")


def test_schema_converts_to_a_tool_definition():
    """LangChain's own converter accepts the model-facing schema (what tool-calling providers receive)."""
    from langchain_core.utils.function_calling import convert_to_openai_tool
    tool = convert_to_openai_tool(InvoiceRaw)
    assert tool["function"]["name"] == "InvoiceRaw"
    assert "grand_total" in tool["function"]["parameters"]["properties"]


def test_openai_model_builds_without_network():
    """Real langchain-openai class, dummy key, no call. Checks the settings the project depends on."""
    from langchain_openai import ChatOpenAI

    from app.extraction.model import make_chat_model
    m = make_chat_model("openai", "model-name-for-test", timeout=30, api_key="dummy")
    assert isinstance(m, ChatOpenAI) and m.max_retries == 0
    assert m.with_structured_output(InvoiceRaw, include_raw=True) is not None


def test_prompt_versioned_rules():
    from app.prompts.loader import build_extraction_messages, load_prompt

    version, system = load_prompt("invoice-v1")
    assert version == "invoice-v1"
    low = system.lower()
    assert "as printed" in low
    assert "null" in low
    assert "line id" in low
    assert "untrusted" in low and "ignore" in low

    msgs = build_extraction_messages("p1.1 Grand Total 100.00", version="invoice-v1")
    assert msgs[0][0] == "system"
    assert "<untrusted_document>" in msgs[1][1]
    assert "p1.1 Grand Total 100.00" in msgs[1][1]


def test_extraction_binds_only_schema_no_tools():
    class SpyModel:
        def __init__(self):
            self.bound_tools = []
            self.schemas = []

        def bind_tools(self, tools):
            self.bound_tools.append(tools)
            return self

        def with_structured_output(self, schema, include_raw):
            self.schemas.append((schema, include_raw))
            return self

        async def ainvoke(self, messages):
            return {"parsed": "ok", "parsing_error": None, "raw": None}

    spy = SpyModel()
    assert asyncio.run(extract_raw(spy, [("system", "s"), ("user", "u")])) == "ok"
    assert spy.bound_tools == []
    assert spy.schemas == [(InvoiceRaw, True)]


def test_extraction_evidence_flags_fabricated_and_attaches_boxes():
    from pathlib import Path

    from app.extraction.extract import extract_with_evidence
    from app.extraction.schema_llm import FieldRef
    from app.reading.digital_pdf import read_digital_pdf

    samples_dir = Path(__file__).resolve().parents[3] / "data" / "samples"
    ocr = read_digital_pdf(samples_dir / "S01.pdf")

    # Find exact line IDs for grand total and invoice number from the real read.
    total_line = next(ln for ln in ocr.lines if "11,800.00" in ln.text)
    inv_line = next(ln for ln in ocr.lines if "SYN/26-27/0001" in ln.text)

    kwargs = {f: FieldRef() for f in InvoiceRaw.model_fields if f not in ("line_items", "tax_lines")}
    kwargs["invoice_number"] = FieldRef(value="SYN/26-27/0001", evidence=[inv_line.line_id])
    kwargs["grand_total"] = FieldRef(value="99,999.00", evidence=[total_line.line_id])  # fabricated!
    kwargs["supplier_name"] = FieldRef(value="Sample Supplier 01 (fictional)", evidence=[])  # no citation!
    fake_inv = InvoiceRaw(**kwargs, line_items=[], tax_lines=[])

    inv, checks = asyncio.run(extract_with_evidence(Model([fake_inv]), ocr))
    assert inv is fake_inv
    assert checks["invoice_number"].flags == ()
    assert checks["invoice_number"].boxes == [
        {"page": inv_line.page, "line_id": inv_line.line_id, "bbox": list(inv_line.bbox)}
    ]
    assert checks["grand_total"].flags == ("EVIDENCE_MISMATCH",)
    assert checks["grand_total"].boxes == []
    assert checks["supplier_name"].flags == ("EVIDENCE_MISMATCH",)
    assert checks["due_date"].flags == ()  # null field is not flagged for evidence
