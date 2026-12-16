"""TallyPrime / Tally XML-over-HTTP ExportSink adapter (Q7)."""

from __future__ import annotations

import asyncio
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from xml.sax.saxutils import escape

from app.extraction.egress import check_remote_service_egress

DEFAULT_BD_VAT_LEDGERS: dict[str, str] = {
    "0": "Input VAT 0%",
    "5": "Input VAT 5%",
    "7.5": "Input VAT 7.5%",
    "10": "Input VAT 10%",
    "15": "Input VAT 15%",
}


@dataclass(frozen=True)
class TallyLedgerConfig:
    purchase_ledger: str = "Purchases"
    vat_ledgers: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_BD_VAT_LEDGERS))
    sd_ledger: str = "Supplementary Duty (SD)"


class TallySinkError(RuntimeError):
    """Raised when Tally returns an error or rejects a voucher import."""


class TallySinkVerificationError(TallySinkError):
    """Raised when a published voucher cannot be read back from Tally."""


def _tally_date(iso_date: str | None) -> str:
    if not iso_date:
        return "20260101"
    return str(iso_date).replace("-", "")[:8]


def _company_tag(company: str) -> str:
    return f"<SVCURRENTCOMPANY>{escape(company)}</SVCURRENTCOMPANY>" if company else ""


def build_exists_xml(idempotency_key: str, *, company: str = "") -> str:
    """Build a Tally TDL Export XML request looking up a voucher by idempotency key."""
    safe_key = escape(idempotency_key)
    return (
        "<ENVELOPE>"
        "<HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST>"
        "<TYPE>Collection</TYPE><ID>DocIntVoucherLookup</ID></HEADER>"
        "<BODY><DESC><STATICVARIABLES>"
        "<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>"
        f"{_company_tag(company)}"
        "</STATICVARIABLES>"
        "<TDL><TDLMESSAGE>"
        '<COLLECTION NAME="DocIntVoucherLookup" ISMODIFY="No">'
        "<TYPE>Voucher</TYPE>"
        "<FETCH>MASTERID,GUID,VOUCHERNUMBER,REFERENCE,NARRATION</FETCH>"
        "<FILTERS>DocIntKeyFilter</FILTERS>"
        "</COLLECTION>"
        '<SYSTEM TYPE="Formulae" NAME="DocIntKeyFilter">'
        f'$NARRATION CONTAINS "docint_key={safe_key};" OR $REFERENCE = "{safe_key}"'
        "</SYSTEM>"
        "</TDLMESSAGE></TDL></DESC></BODY>"
        "</ENVELOPE>"
    )


def _ledger_entry(name: str, *, deemed_positive: bool, amount: Decimal) -> str:
    return (
        "<ALLLEDGERENTRIES.LIST>"
        f"<LEDGERNAME>{escape(name)}</LEDGERNAME>"
        f"<ISDEEMEDPOSITIVE>{'Yes' if deemed_positive else 'No'}</ISDEEMEDPOSITIVE>"
        f"<AMOUNT>{amount:.2f}</AMOUNT>"
        "</ALLLEDGERENTRIES.LIST>"
    )


def _norm_rate_key(rate: Any) -> str:
    d = Decimal(str(rate)).normalize()
    text = format(d, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def build_voucher_xml(
    payload: dict[str, Any],
    idempotency_key: str,
    *,
    company: str = "",
    voucher_type: str = "Purchase",
    sign: int = 1,
    reason: str | None = None,
    ledger_config: TallyLedgerConfig | None = None,
) -> str:
    """Build a Tally XML Import ENVELOPE for a Purchase voucher or Debit Note reversal."""
    data = payload.get("data") or payload
    supplier = escape(str(data.get("supplier_name") or "Unknown Supplier"))
    inv_no = escape(str(data.get("invoice_number") or idempotency_key))
    vch_date = _tally_date(data.get("invoice_date"))
    currency = escape(str(data.get("currency") or "BDT"))
    total = Decimal(str(data.get("grand_total") or "0"))
    narration_text = f"docint_key={idempotency_key}; currency={currency}"
    if reason:
        narration_text = f"{narration_text}; reason={reason}"

    supplier_entry = _ledger_entry(
        str(data.get("supplier_name") or "Unknown Supplier"),
        deemed_positive=(sign <= 0),
        amount=total * sign,
    )

    debit_entries: list[str] = []
    if ledger_config is not None and data.get("subtotal") is not None and data.get("tax_lines"):
        subtotal = Decimal(str(data["subtotal"]))
        tax_alloc = Decimal("0")
        tax_entries: list[tuple[str, Decimal]] = []
        for tl in data["tax_lines"]:
            amt_raw = tl.get("amount")
            if amt_raw is None:
                continue
            amt = Decimal(str(amt_raw))
            if amt == 0:
                continue
            label = str(tl.get("label") or "").strip().lower()
            if label in {"sd", "supplementary duty"}:
                ledger = ledger_config.sd_ledger
            else:
                rate_key = _norm_rate_key(tl.get("rate") or "0")
                ledger = ledger_config.vat_ledgers.get(rate_key, f"Input VAT {rate_key}%")
            tax_entries.append((ledger, amt))
            tax_alloc += amt

        purchase_amt = (
            total - tax_alloc if abs((subtotal + tax_alloc) - total) > Decimal("0.01") else subtotal
        )
        debit_entries.append(
            _ledger_entry(
                ledger_config.purchase_ledger,
                deemed_positive=(sign > 0),
                amount=-purchase_amt * sign,
            )
        )
        for ledger, amt in tax_entries:
            debit_entries.append(
                _ledger_entry(ledger, deemed_positive=(sign > 0), amount=-amt * sign)
            )
    else:
        purchase_name = ledger_config.purchase_ledger if ledger_config else "Purchases"
        debit_entries.append(
            _ledger_entry(purchase_name, deemed_positive=(sign > 0), amount=-total * sign)
        )

    return (
        "<ENVELOPE>"
        "<HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER>"
        "<BODY><IMPORTDATA><REQUESTDESC>"
        "<REPORTNAME>Vouchers</REPORTNAME>"
        f"<STATICVARIABLES>{_company_tag(company)}</STATICVARIABLES>"
        "</REQUESTDESC><REQUESTDATA>"
        '<TALLYMESSAGE xmlns:UDF="TallyUDF">'
        f'<VOUCHER VCHTYPE="{escape(voucher_type)}" ACTION="Create">'
        f"<DATE>{vch_date}</DATE>"
        f"<VOUCHERTYPENAME>{escape(voucher_type)}</VOUCHERTYPENAME>"
        f"<VOUCHERNUMBER>{inv_no}</VOUCHERNUMBER>"
        f"<REFERENCE>{escape(idempotency_key)}</REFERENCE>"
        f"<PARTYLEDGERNAME>{supplier}</PARTYLEDGERNAME>"
        f"<NARRATION>{escape(narration_text)}</NARRATION>"
        f"{supplier_entry}"
        f"{''.join(debit_entries)}"
        "</VOUCHER>"
        "</TALLYMESSAGE>"
        "</REQUESTDATA></IMPORTDATA></BODY>"
        "</ENVELOPE>"
    )


def _post_xml_sync(url: str, xml_body: str, timeout: float) -> str:
    req = urllib.request.Request(
        url,
        data=xml_body.encode("utf-8"),
        headers={"Content-Type": "application/xml; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8")
    except urllib.error.URLError as exc:
        raise TallySinkError(f"Tally HTTP request failed: {exc}") from exc


def _extract_voucher_id(xml_text: str) -> str | None:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise TallySinkError(f"Invalid XML response from Tally: {exc}") from exc

    for voucher in root.iter("VOUCHER"):
        for tag in ("MASTERID", "GUID", "VOUCHERNUMBER"):
            val = voucher.findtext(tag)
            if val and val.strip():
                return val.strip()
        attr_id = voucher.attrib.get("REMOTEID") or voucher.attrib.get("MASTERID")
        if attr_id:
            return attr_id
    return None


def _check_import_result(xml_text: str) -> None:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise TallySinkError(f"Invalid XML import response from Tally: {exc}") from exc

    line_err = root.findtext(".//LINEERROR")
    if line_err and line_err.strip():
        raise TallySinkError(f"Tally import error: {line_err.strip()}")
    created = root.findtext(".//CREATED")
    errors = root.findtext(".//ERRORS")
    if errors and int(errors.strip() or "0") > 0:
        raise TallySinkError(f"Tally reported {errors.strip()} import error(s)")
    if created is not None and int(created.strip() or "0") < 1:
        raise TallySinkError("Tally did not create voucher (CREATED < 1)")


class TallyExportSink:
    """TallyPrime XML-over-HTTP sink implementing ExportSink with read-back & reversal."""

    name = "tally"

    def __init__(
        self,
        url: str = "http://localhost:9000",
        *,
        company: str = "",
        timeout_seconds: float = 15.0,
        allowed_hosts: Sequence[str] | str | None = None,
    ) -> None:
        self.url = url
        self.company = company
        self.timeout_seconds = timeout_seconds
        self.allowed_hosts = allowed_hosts

    async def _post(self, xml_body: str) -> str:
        if not (self.url or "").strip():
            raise TallySinkError("TALLY_URL not set")
        check_remote_service_egress(
            self.url,
            allowed_hosts=self.allowed_hosts,
            service="Tally",
        )
        return await asyncio.to_thread(_post_xml_sync, self.url, xml_body, self.timeout_seconds)

    async def exists(self, idempotency_key: str) -> str | None:
        resp_xml = await self._post(build_exists_xml(idempotency_key, company=self.company))
        return _extract_voucher_id(resp_xml)

    async def publish(self, payload: dict[str, Any], idempotency_key: str) -> str:
        existing = await self.exists(idempotency_key)
        if existing is not None:
            return existing

        import_xml = build_voucher_xml(payload, idempotency_key, company=self.company)
        resp_xml = await self._post(import_xml)
        _check_import_result(resp_xml)

        verified = await self.exists(idempotency_key)
        if verified is None:
            raise TallySinkVerificationError(
                f"Voucher read-back verification failed for key={idempotency_key}"
            )
        return verified

    async def reverse(
        self,
        payload: dict[str, Any],
        idempotency_key: str,
        *,
        reason: str = "Reversal",
    ) -> str:
        """Post a compensating Debit Note voucher idempotently and verify on read-back."""
        rev_key = f"rev:{idempotency_key}"
        existing = await self.exists(rev_key)
        if existing is not None:
            return existing

        import_xml = build_voucher_xml(
            payload,
            rev_key,
            company=self.company,
            voucher_type="Debit Note",
            sign=-1,
            reason=reason,
        )
        resp_xml = await self._post(import_xml)
        _check_import_result(resp_xml)

        verified = await self.exists(rev_key)
        if verified is None:
            raise TallySinkVerificationError(
                f"Reversal read-back verification failed for key={rev_key}"
            )
        return verified
