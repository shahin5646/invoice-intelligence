import psycopg
import pytest
from helpers import add_document, add_job, add_tenant, admin, run_async, scalar

pytestmark = [pytest.mark.integration, pytest.mark.security]


async def as_api(conn, tenant=None):
    await conn.execute("SET LOCAL ROLE docint_api")
    if tenant:
        await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))


def test_tenant_isolation_audit_and_keys(dsn):
    async def run():
        a = await admin(dsn)
        t1, t2 = await add_tenant(a), await add_tenant(a)
        d1, d2 = await add_document(a, t1), await add_document(a, t2)
        async with a.transaction():
            await as_api(a, t1)
            assert await scalar(a, "SELECT count(*) FROM documents") == 1
        async with a.transaction():
            await as_api(a)
            assert await scalar(a, "SELECT count(*) FROM documents") == 0
        for statement in ("DELETE FROM audit_log", "UPDATE audit_log SET action = 'x'"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                async with a.transaction():
                    await as_api(a, t1)
                    await a.execute(statement)
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            async with a.transaction():
                await as_api(a, t1)
                await add_job(a, t1, d2, "process", "cross-tenant")
        insert = """INSERT INTO invoice_keys (tenant_id, jurisdiction, supplier_key, invoice_no,
            fiscal_year, document_id) VALUES (%s, 'IN-GST', 'S', 'INV1', '2026-27', %s)
            ON CONFLICT DO NOTHING RETURNING 1"""
        d3 = await add_document(a, t1)
        assert await (await a.execute(insert, (t1, d1))).fetchone()
        assert not await (await a.execute(insert, (t1, d3))).fetchone()
    run_async(run())


def test_tenant_settings_are_private(dsn):
    async def run():
        a = await admin(dsn)
        t1, _ = await add_tenant(a), await add_tenant(a)
        async with a.transaction():
            await as_api(a, t1)
            assert await scalar(a, "SELECT array_agg(id) FROM tenants") == [t1]
        async with a.transaction():
            await as_api(a)
            assert await scalar(a, "SELECT count(*) FROM tenants") == 0
    run_async(run())
