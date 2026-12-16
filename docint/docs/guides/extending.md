# Extending DocInt: `JurisdictionPack` and `ExportSink`

## Adding a `JurisdictionPack`

1. Create a module under `backend/src/app/rules/packs/` implementing the `JurisdictionPack` protocol (`backend/src/app/rules/registry.py`):
   - `code: str`
   - `default_currency: str | None`
   - `detect(ocr: OcrDoc) -> float`
   - `normalise_tax_id(s: str) -> str`
   - `fiscal_year(d: date) -> str`
   - `tax_rate_set(as_of: date) -> set[Decimal]`
   - `expected_tax_lines(inv: Invoice) -> list[str]`
   - `rules() -> list[Rule]`
2. Register detection in `backend/src/app/rules/packs/__init__.py` and `_pack_for` in `backend/src/app/graph/services.py`.
3. Add table-driven pass/fail unit tests in `backend/tests/unit/`.

## Adding an `ExportSink`

1. Implement the `ExportSink` protocol (`backend/src/app/exports.py`):
   - `name: str`
   - `async def exists(self, idempotency_key: str) -> str | None`
   - `async def publish(self, payload: dict[str, Any], idempotency_key: str) -> str`
2. Guard any remote HTTP endpoint with `check_remote_service_egress(..., service="<name>")` (`backend/src/app/extraction/egress.py`).
3. See `backend/src/app/sinks/tally.py` and `backend/src/app/sinks/zoho.py` for reference implementations.
