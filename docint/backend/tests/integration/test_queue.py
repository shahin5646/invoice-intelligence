import asyncio

import pytest
from fakes import Fake
from helpers import add_document, add_job, add_tenant, admin, run_async, scalar, worker
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from app.graph.builder import Policy, build_graph
from app.jobs.jobqueue import claim, finish
from app.jobs.worker import work_one

pytestmark = pytest.mark.integration


def test_lock_and_reclaim(dsn):
    async def run():
        a = await admin(dsn)
        t = await add_tenant(a)
        d = await add_document(a, t)
        await add_job(a, t, d, "process", "p1")
        await add_job(a, t, d, "resume", "r1")
        w1, w2 = await worker(dsn), await worker(dsn)
        assert (await claim(w1))["dedup_key"] == "p1"
        assert await claim(w2) is None, "a locked document must not be claimed"
        await w1.close()                                   # worker dies mid-job
        await asyncio.sleep(0.3)
        job = await claim(w2)
        assert job["dedup_key"] == "p1" and job["attempts"] == 2
        await finish(w2, job)
        assert (await claim(w2))["dedup_key"] == "r1"
    run_async(run())


def test_job_that_kills_workers_is_stopped(dsn):
    async def run():
        a = await admin(dsn)
        t = await add_tenant(a)
        d = await add_document(a, t)
        await add_job(a, t, d, "process", "poison")
        attempts = []
        for _ in range(4):
            w = await worker(dsn)
            job = await claim(w)
            attempts.append(job and job["attempts"])
            await w.close()
            await asyncio.sleep(0.2)
        assert attempts == [1, 2, 3, None]
        assert await scalar(a, "SELECT status FROM jobs") == "dead"
        assert await scalar(a, "SELECT status FROM documents") == "QUARANTINED"
    run_async(run())


def test_failed_job_is_requeued_with_a_delay(dsn):
    async def run():
        a = await admin(dsn)
        t = await add_tenant(a)
        d = await add_document(a, t)
        await add_job(a, t, d, "process", "flaky")
        w = await worker(dsn)
        await finish(w, await claim(w), error="ConnectionError")
        assert await scalar(a, "SELECT status FROM jobs") == "queued"
        assert await scalar(a, "SELECT available_at > now() FROM jobs")
        assert await claim(w) is None, "must wait before retrying"
    run_async(run())


def test_concurrent_claims_are_distinct(dsn):
    async def run():
        a = await admin(dsn)
        t = await add_tenant(a)
        for i in range(40):
            await add_job(a, t, await add_document(a, t), "process", f"p{i}")
        workers = [await worker(dsn) for _ in range(30)]
        jobs = [j for j in await asyncio.gather(*(claim(w) for w in workers)) if j]
        assert len(jobs) == 30 and len({j["id"] for j in jobs}) == 30
        assert await claim(await worker(dsn)) is not None
    run_async(run())


def test_worker_to_graph_end_to_end(dsn):
    async def run():
        a = await admin(dsn)
        t = await add_tenant(a)
        d = await add_document(a, t)
        await add_job(a, t, d, "process", f"process:{d}:1")
        async with AsyncPostgresSaver.from_conn_string(dsn) as cp:
            await cp.setup()
            fake = Fake()
            graph = build_graph(fake, Policy(), cp)
            w = await worker(dsn)
            await work_one(w, graph)
            task = f"{d}:1"
            await add_job(a, t, d, "resume", f"resume:{task}", task)
            await work_one(w, graph)
            assert fake.log[-1] == "finalize"
            assert await scalar(a, "SELECT count(*) FROM jobs WHERE status = 'done'") == 2
            assert not await work_one(w, graph)
    run_async(run())
