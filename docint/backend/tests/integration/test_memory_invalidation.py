"""Tests for vendor memory invalidation triggers (M9.2): schema version, spike, age, 50-cap."""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from helpers import add_tenant, admin, run_async, scalar
from psycopg_pool import AsyncConnectionPool

from app.api.deps import tenant_tx
from app.vendor_memory import (
    MAX_VENDOR_EXAMPLES,
    check_and_invalidate_on_spike,
    fetch_vendor_memory,
    invalidate_vendor_memory,
    record_approved_corrections,
)

pytestmark = pytest.mark.integration


def test_memory_invalidation_schema_spike_age_and_50_cap(dsn):
    async def run() -> None:
        a = await admin(dsn)
        t = str(await add_tenant(a))
        await a.close()

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            tax_id = "0012345670101"
            ocr = f"MUSHAK 6.3\nBIN: {tax_id}\nAcme Vendor"

            # 1. 50-per-vendor cap: record 60 corrections -> only newest 50 kept
            async with tenant_tx(pool, t) as conn:
                corrs = [
                    {
                        "field_path": "invoice_number",
                        "old_value": f"OLD-{i}",
                        "new_value": f"NEW-{i}",
                        "reason_code": "ocr_misread",
                    }
                    for i in range(60)
                ]
                await record_approved_corrections(
                    conn,
                    tenant_id=t,
                    supplier_tax_id=tax_id,
                    supplier_name="Acme Vendor",
                    corrections=corrs,
                    schema_version="inv-1.0",
                    approved_by="reviewer-1",
                )

            async with tenant_tx(pool, t) as conn:
                mem = await fetch_vendor_memory(
                    conn, ocr_text=ocr, schema_version="inv-1.0", spike_min_docs=999
                )
            assert mem is not None
            assert len(mem["corrections"]) == MAX_VENDOR_EXAMPLES
            assert mem["corrections"][0]["correct_value"] == "NEW-10"
            assert mem["corrections"][-1]["correct_value"] == "NEW-59"

            # 2. Schema-version change invalidates old-schema memory
            async with tenant_tx(pool, t) as conn:
                mem_v2 = await fetch_vendor_memory(
                    conn, ocr_text=ocr, schema_version="inv-2.0", spike_min_docs=999
                )
            assert mem_v2 is None

            # 3. 180-day age cutoff drops stale entries while keeping fresh ones
            old_ts = (datetime.now(UTC) - timedelta(days=181)).isoformat()
            fresh_ts = (datetime.now(UTC) - timedelta(days=5)).isoformat()
            aged_list = [
                {
                    "field": "invoice_date",
                    "correct_value": "2025-01-01",
                    "schema_version": "inv-1.0",
                    "created_at": old_ts,
                },
                {
                    "field": "invoice_date",
                    "correct_value": "2026-12-07",
                    "schema_version": "inv-1.0",
                    "created_at": fresh_ts,
                },
            ]
            a = await admin(dsn)
            await a.execute(
                "UPDATE vendor_profiles SET corrections = %s::jsonb WHERE tenant_id = %s",
                (json.dumps(aged_list), t),
            )
            await a.close()

            async with tenant_tx(pool, t) as conn:
                mem_aged = await fetch_vendor_memory(
                    conn, ocr_text=ocr, schema_version="inv-1.0", spike_min_docs=999
                )
            assert mem_aged is not None
            assert len(mem_aged["corrections"]) == 1
            assert mem_aged["corrections"][0]["correct_value"] == "2026-12-07"

            # 4. Correction-rate spike invalidates and disables vendor memory
            a = await admin(dsn)
            await a.execute(
                "UPDATE vendor_profiles SET doc_count = 6, correction_count = 5 WHERE tenant_id = %s",
                (t,),
            )
            await a.close()

            async with tenant_tx(pool, t) as conn:
                spiked = await check_and_invalidate_on_spike(conn, tenant_id=t, tax_id=tax_id)
            assert spiked is True

            async with tenant_tx(pool, t) as conn:
                mem_after_spike = await fetch_vendor_memory(
                    conn, ocr_text=ocr, schema_version="inv-1.0"
                )
            assert mem_after_spike is None

            # 5. Manual invalidation on another vendor clears corrections & logs memory.invalidated
            tax_id_2 = "0099988870202"
            async with tenant_tx(pool, t) as conn:
                await record_approved_corrections(
                    conn,
                    tenant_id=t,
                    supplier_tax_id=tax_id_2,
                    supplier_name="Beta Vendor",
                    corrections=[
                        {
                            "field_path": "grand_total",
                            "old_value": "100.00",
                            "new_value": "115.00",
                            "reason_code": "wrong_field",
                        }
                    ],
                    schema_version="inv-1.0",
                    approved_by=str(uuid.uuid4()),
                )
                cleared = await invalidate_vendor_memory(
                    conn, tenant_id=t, tax_id=tax_id_2, reason="operator_reset"
                )
            assert cleared == 1
        finally:
            await pool.close()

        a = await admin(dsn)
        assert (
            await scalar(
                a,
                "SELECT count(*) FROM audit_log WHERE tenant_id = %s AND action = 'memory.invalidated'",
                (t,),
            )
            == 2
        )
        await a.close()

    run_async(run())
