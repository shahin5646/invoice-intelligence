"""Integration tests for tenant-filtered tsvector + pgvector hybrid search with RRF (M10.2)."""

import sys
import uuid
from pathlib import Path

import httpx
import pytest
from helpers import add_document, add_tenant, admin, run_async, scalar
from psycopg_pool import AsyncConnectionPool

from app.api.auth import sign_token
from app.api.deps import tenant_tx
from app.api.main import create_app
from app.contracts.search import HashedNgramEmbedder, hybrid_search_clauses, index_contract_clauses
from app.core.config import Settings
from app.storage import LocalStorage

EVALS_DIR = Path(__file__).resolve().parents[2] / "evals"
sys.path[:0] = [str(EVALS_DIR)]
from m10_2_retrieval_eval import evaluate_models  # noqa: E402

pytestmark = pytest.mark.integration


def test_hybrid_search_stores_model_version_fuses_rrf_and_isolates_tenants(dsn):
    async def run() -> None:
        a = await admin(dsn)
        t_a = str(await add_tenant(a))
        t_b = str(await add_tenant(a))
        doc_a = str(await add_document(a, t_a))
        doc_b = str(await add_document(a, t_b))
        await a.close()

        embedder = HashedNgramEmbedder()
        clauses_a = [
            {
                "clause_id": "c1",
                "category": "auto_renewal",
                "page": 1,
                "char_start": 0,
                "char_end": 75,
                "quote": "This contract automatically renews unless 90 days prior notice is given.",
            },
            {
                "clause_id": "c2",
                "category": "governing_law",
                "page": 2,
                "char_start": 10,
                "char_end": 65,
                "quote": "This agreement is governed by the laws of Bangladesh.",
            },
        ]
        clauses_b = [
            {
                "clause_id": "b1",
                "category": "auto_renewal",
                "page": 1,
                "char_start": 0,
                "char_end": 70,
                "quote": "Tenant B secret auto-renewal clause 90 days notice in Singapore.",
            }
        ]

        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            async with tenant_tx(pool, t_a) as conn_a:
                assert (
                    await index_contract_clauses(
                        conn_a, tenant_id=t_a, document_id=doc_a, clauses=clauses_a, embedder=embedder
                    )
                    == 2
                )
            async with tenant_tx(pool, t_b) as conn_b:
                assert (
                    await index_contract_clauses(
                        conn_b, tenant_id=t_b, document_id=doc_b, clauses=clauses_b, embedder=embedder
                    )
                    == 1
                )

            # Tenant A hybrid search finds Tenant A's clause and NEVER leaks Tenant B's
            async with tenant_tx(pool, t_a) as conn_a:
                hits = await hybrid_search_clauses(
                    conn_a, query="auto renewal 90 days notice", embedder=embedder, top_k=5
                )
            assert len(hits) == 2
            assert hits[0]["clause_id"] == "c1"
            assert hits[0]["embedding_model"] == "char-ngram-3-5"
            assert hits[0]["embedding_version"] == "v2"
            assert all(h["document_id"] == doc_a for h in hits)
        finally:
            await pool.close()

        a = await admin(dsn)
        assert (
            await scalar(
                a,
                "SELECT count(*) FROM contract_clauses WHERE tenant_id = %s AND embedding_version = 'v2'",
                (t_a,),
            )
            == 2
        )
        await a.close()

    run_async(run())

    eval_res = evaluate_models()
    assert eval_res["models"][-1]["recall_at_10"] >= 0.9


def test_contracts_search_and_clauses_api_endpoints(dsn, tmp_path):
    async def run() -> None:
        a = await admin(dsn)
        t_a = str(await add_tenant(a))
        t_b = str(await add_tenant(a))
        doc_a = str(await add_document(a, t_a))
        doc_b = str(await add_document(a, t_b))
        await a.close()

        embedder = HashedNgramEmbedder()
        pool = AsyncConnectionPool(dsn, min_size=1, max_size=4, open=False)
        await pool.open()
        try:
            async with tenant_tx(pool, t_a) as conn_a:
                await index_contract_clauses(
                    conn_a,
                    tenant_id=t_a,
                    document_id=doc_a,
                    clauses=[
                        {
                            "clause_id": "c-a1",
                            "category": "termination",
                            "page": 1,
                            "char_start": 0,
                            "char_end": 55,
                            "quote": "Either party may terminate with 30 days written notice.",
                        }
                    ],
                    embedder=embedder,
                )
            async with tenant_tx(pool, t_b) as conn_b:
                await index_contract_clauses(
                    conn_b,
                    tenant_id=t_b,
                    document_id=doc_b,
                    clauses=[
                        {
                            "clause_id": "c-b1",
                            "category": "termination",
                            "page": 1,
                            "char_start": 0,
                            "char_end": 52,
                            "quote": "Tenant B secret termination with 30 days notice.",
                        }
                    ],
                    embedder=embedder,
                )

            secret = "contract-search-secret"
            settings = Settings(database_url=dsn, storage_root=str(tmp_path), auth_secret=secret)
            app = create_app(settings, pool=pool, storage=LocalStorage(tmp_path))
            tok_a = sign_token(
                tenant_id=t_a, user_id=str(uuid.uuid4()), role="uploader", secret=secret
            )
            headers_a = {"Authorization": f"Bearer {tok_a}"}

            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    search_resp = await client.post(
                        "/contracts/search",
                        json={"query": "terminate 30 days written notice", "top_k": 5},
                        headers=headers_a,
                    )
                    assert search_resp.status_code == 200
                    results = search_resp.json()["results"]
                    assert len(results) == 1
                    assert results[0]["clause_id"] == "c-a1"
                    assert results[0]["document_id"] == doc_a

                    clauses_resp = await client.get(f"/contracts/{doc_a}/clauses", headers=headers_a)
                    assert clauses_resp.status_code == 200
                    assert len(clauses_resp.json()["clauses"]) == 1

                    cross_resp = await client.get(f"/contracts/{doc_b}/clauses", headers=headers_a)
                    assert cross_resp.status_code == 404
        finally:
            await pool.close()

    run_async(run())
