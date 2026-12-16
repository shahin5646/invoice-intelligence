"""Worker loop and process entry point for DocInt."""

import asyncio
import logging
import signal
import sys

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.core.config import Settings, load
from app.extraction.egress import is_remote_llm_endpoint
from app.extraction.model import make_chat_model
from app.graph.builder import Policy, build_graph
from app.graph.runner import run_job
from app.graph.services import GraphServices
from app.jobs.jobqueue import claim, finish
from app.observability import send_alert_webhook
from app.reading.preprocess import ReadingLimits
from app.storage import build_storage

logger = logging.getLogger(__name__)

JOB_DEADLINE = 600   # seconds; the outer limit above the per-node timeouts


async def _notify_alert(
    webhook_url: str,
    allowed_hosts: tuple[str, ...],
    *,
    tenant_id: str,
    doc_id: str,
    job_id: int,
    status: str,
    error_class: str,
) -> None:
    if not webhook_url:
        return
    try:
        await asyncio.to_thread(
            send_alert_webhook,
            webhook_url,
            {
                "tenant_id": tenant_id,
                "doc_id": doc_id,
                "job_id": job_id,
                "status": status,
                "error_class": error_class,
            },
            allowed_hosts=allowed_hosts,
        )
    except Exception:
        logger.warning("alert_webhook_failed job_id=%s", job_id)


async def work_one(
    conn,
    graph,
    *,
    job_deadline: float = JOB_DEADLINE,
    alert_webhook_url: str = "",
    alert_allowed_hosts: tuple[str, ...] = (),
) -> bool:
    """`conn` is this worker slot's own autocommit connection; it holds the document lock."""
    job = await claim(conn)
    if job is None:
        return False
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(job["tenant_id"]),))
            cur = conn.cursor(row_factory=dict_row)
            await cur.execute(
                """SELECT file_key, status, current_run FROM documents
                   WHERE id = %s""",
                (job["document_id"],),
            )
            document = await cur.fetchone()
            await conn.execute(
                """UPDATE documents SET status = 'PROCESSING'
                   WHERE id = %s AND status = 'QUEUED'""",
                (job["document_id"],),
            )
        logger.info(
            "job_started job_id=%s kind=%s doc_id=%s",
            job["id"],
            job.get("kind", "process"),
            job["document_id"],
        )
        await asyncio.wait_for(run_job(graph, job, document), job_deadline)
        await finish(conn, job)
        logger.info(
            "job_finished job_id=%s kind=%s doc_id=%s",
            job["id"],
            job.get("kind", "process"),
            job["document_id"],
        )
    except Exception as exc:
        logger.warning(
            "job_failed job_id=%s doc_id=%s error=%s",
            job["id"],
            job["document_id"],
            type(exc).__name__,
        )
        if type(exc).__name__ == "DemoUnsupportedDocumentError":
            async with conn.transaction():
                await conn.execute(
                    "SELECT set_config('app.tenant_id', %s, true)", (str(job["tenant_id"]),)
                )
                await conn.execute(
                    "UPDATE documents SET status = 'QUARANTINED', failure_reason = %s WHERE id = %s",
                    ("demo supports the sample files only", job["document_id"]),
                )
            await finish(conn, job, error="DemoUnsupportedDocumentError")
            await _notify_alert(
                alert_webhook_url,
                alert_allowed_hosts,
                tenant_id=str(job["tenant_id"]),
                doc_id=str(job["document_id"]),
                job_id=int(job["id"]),
                status="QUARANTINED",
                error_class="DemoUnsupportedDocumentError",
            )
        elif type(exc).__name__ == "RemoteEgressBlockedError":
            async with conn.transaction():
                await conn.execute(
                    "SELECT set_config('app.tenant_id', %s, true)", (str(job["tenant_id"]),)
                )
                await conn.execute(
                    "UPDATE documents SET status = 'EGRESS_BLOCKED', failure_reason = %s WHERE id = %s",
                    ("remote model not approved for real data (Q4)", job["document_id"]),
                )
            await finish(conn, job, error="RemoteEgressBlockedError")
            await _notify_alert(
                alert_webhook_url,
                alert_allowed_hosts,
                tenant_id=str(job["tenant_id"]),
                doc_id=str(job["document_id"]),
                job_id=int(job["id"]),
                status="EGRESS_BLOCKED",
                error_class="RemoteEgressBlockedError",
            )
        else:
            err_name = type(exc).__name__
            await finish(conn, job, error=err_name)      # never log document contents
            if int(job["attempts"]) >= int(job["max_attempts"]):
                await _notify_alert(
                    alert_webhook_url,
                    alert_allowed_hosts,
                    tenant_id=str(job["tenant_id"]),
                    doc_id=str(job["document_id"]),
                    job_id=int(job["id"]),
                    status="DEAD_LETTER",
                    error_class=err_name,
                )
    return True


async def worker_slot(
    dsn: str,
    graph,
    stop_event: asyncio.Event,
    *,
    poll_interval: float = 0.5,
    job_deadline: float = JOB_DEADLINE,
    alert_webhook_url: str = "",
    alert_allowed_hosts: tuple[str, ...] = (),
) -> None:
    """Run one worker slot on its own dedicated autocommit connection until stopped."""
    conn = await AsyncConnection.connect(dsn, autocommit=True)
    try:
        while not stop_event.is_set():
            did_work = await work_one(
                conn,
                graph,
                job_deadline=job_deadline,
                alert_webhook_url=alert_webhook_url,
                alert_allowed_hosts=alert_allowed_hosts,
            )
            if not did_work:
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=poll_interval)
                except TimeoutError:
                    pass
    finally:
        await conn.close()


async def run_worker(
    settings: Settings | None = None,
    *,
    stop_event: asyncio.Event | None = None,
    poll_interval: float = 0.5,
    job_deadline: float = JOB_DEADLINE,
    llm=None,
) -> None:
    """Start `worker_slots` concurrent worker loops until `stop_event` is set."""
    cfg = settings or load()
    stop = stop_event or asyncio.Event()
    model = llm
    if model is None and (cfg.llm_provider == "fake" or (cfg.llm_provider and cfg.llm_model)):
        model = make_chat_model(
            cfg.llm_provider,
            cfg.llm_model or "fake-demo",
            environment=cfg.environment,
        )

    storage = build_storage(cfg)
    limits = ReadingLimits(
        max_file_mb=cfg.max_file_mb,
        max_pages=cfg.max_pages,
        max_pixels=cfg.max_pixels,
        ocr_lang=cfg.ocr_lang,
    )
    pool = AsyncConnectionPool(
        cfg.database_url, min_size=1, max_size=max(2, cfg.worker_slots + 2), open=False
    )
    await pool.open()
    try:
        checkpointer = AsyncPostgresSaver(pool)
        services = GraphServices(
            pool,
            storage,
            model,
            model_name=cfg.llm_model or ("fake-demo" if cfg.llm_provider == "fake" else "unset"),
            reading_limits=limits,
            ocr_mode=cfg.ocr_mode,
            remote_llm_egress=is_remote_llm_endpoint(
                cfg.llm_provider, allowed_hosts=cfg.llm_allowed_hosts
            ),
            allow_remote_llm_on_real_data=cfg.allow_remote_llm_on_real_data,
        )
        graph = build_graph(services, Policy(auto_approve=cfg.auto_approve), checkpointer)
        await asyncio.gather(
            *(
                worker_slot(
                    cfg.database_url,
                    graph,
                    stop,
                    poll_interval=poll_interval,
                    job_deadline=job_deadline,
                    alert_webhook_url=cfg.alert_webhook_url,
                    alert_allowed_hosts=cfg.alert_allowed_hosts,
                )
                for _ in range(cfg.worker_slots)
            )
        )
    finally:
        await pool.close()


def _install_signal_handlers(loop: asyncio.AbstractEventLoop, stop_event: asyncio.Event) -> None:
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop_event.set))


def main() -> None:
    """CLI entry point for the worker process."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    async def _run() -> None:
        stop_event = asyncio.Event()
        _install_signal_handlers(asyncio.get_running_loop(), stop_event)
        logger.info("DocInt worker started")
        await run_worker(stop_event=stop_event)

    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    try:
        asyncio.run(_run(), loop_factory=loop_factory)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
