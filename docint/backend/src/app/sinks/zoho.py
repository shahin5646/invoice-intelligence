"""Zoho Books cloud accounting ExportSink adapter (P6.1)."""

from __future__ import annotations

import asyncio
import json
import urllib.request
from typing import Any

from app.extraction.egress import check_remote_service_egress


def build_zoho_bill_payload(payload: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
    """Map an approved DocInt invoice extraction into a Zoho Books Bill JSON payload."""
    data = payload.get("data") or payload
    line_items = []
    for item in data.get("line_items") or []:
        line_items.append(
            {
                "name": item.get("description") or "Item",
                "quantity": item.get("quantity") or item.get("qty") or "1",
                "rate": item.get("rate") or item.get("unit_price") or item.get("amount") or "0",
                "item_total": item.get("amount") or "0",
                "tax_percentage": item.get("tax_rate"),
            }
        )
    return {
        "bill_number": data.get("invoice_number") or idempotency_key,
        "reference_number": idempotency_key,
        "date": data.get("invoice_date"),
        "vendor_name": data.get("supplier_name") or "Unknown Supplier",
        "vendor_tax_id": data.get("supplier_tax_id"),
        "currency_code": data.get("currency") or "BDT",
        "sub_total": data.get("subtotal"),
        "total": data.get("grand_total") or "0",
        "tax_lines": data.get("tax_lines") or [],
        "line_items": line_items,
    }


class ZohoBooksExportSink:
    """Cloud accounting ExportSink posting approved Bills to Zoho Books API (egress-guarded)."""

    name = "zoho_books"

    def __init__(
        self,
        *,
        base_url: str,
        organization_id: str,
        access_token: str,
        allowed_hosts: tuple[str, ...] | None = None,
        timeout_s: float = 15.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.organization_id = organization_id
        self.access_token = access_token
        self.allowed_hosts = allowed_hosts
        self.timeout_s = timeout_s

    async def exists(self, idempotency_key: str) -> str | None:
        url = (
            f"{self.base_url}/api/v3/bills?organization_id={self.organization_id}"
            f"&reference_number={idempotency_key}"
        )
        check_remote_service_egress(url, allowed_hosts=self.allowed_hosts, service="zoho")
        req = urllib.request.Request(
            url,
            headers={"Authorization": f"Zoho-oauthtoken {self.access_token}"},
            method="GET",
        )

        def _get():
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                return json.loads(resp.read().decode("utf-8"))

        data = await asyncio.to_thread(_get)
        bills = data.get("bills") or []
        return str(bills[0]["bill_id"]) if bills else None

    async def publish(self, payload: dict[str, Any], idempotency_key: str) -> str:
        url = f"{self.base_url}/api/v3/bills?organization_id={self.organization_id}"
        check_remote_service_egress(url, allowed_hosts=self.allowed_hosts, service="zoho")
        bill = build_zoho_bill_payload(payload, idempotency_key)
        req = urllib.request.Request(
            url,
            data=json.dumps(bill).encode("utf-8"),
            headers={
                "Authorization": f"Zoho-oauthtoken {self.access_token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )

        def _post():
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                return json.loads(resp.read().decode("utf-8"))

        resp_data = await asyncio.to_thread(_post)
        return str((resp_data.get("bill") or {}).get("bill_id") or idempotency_key)
