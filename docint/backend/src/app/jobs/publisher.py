"""Outbox publisher process with leases, backoff, and exists(key) pre-check (M8.2)."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.audit import write_audit_event
from app.core.config import Settings, load
from app.exports import ExportSink
from app.sinks.tally import TallyExportSink

logger = logging.getLogger(__name__)

LEASE_SECONDS = 60
MAX_ATTEMPTS = 5
BASE_BACKOFF_SECONDS = 30


async def claim_outbox(conn: AsyncConnection[Any], *, lease_seconds: int = LEASE_SECONDS) -> dict | None:
    """Claim one ready or lease-expired outbox row using FOR UPDATE SKIP LOCKED."""
    async with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        await cur.execute(
            """SELECT id FROM outbox
               WHERE (status IN ('pending', 'failed') AND next_attempt_at <= now())
                  OR (status = 'sending' AND locked_until <= now())
               ORDER BY next_attempt_at ASC, created_at ASC
               LIMIT 1
               FOR UPDATE SKIP LOCKED"""
        )
        picked = await cur.fetchone()
        if picked is None:
            return None
        await cur.execute(
            """UPDATE outbox
               SET status = 'sending',
                   attempts = attempts + 1,
                   locked_until = now() + make_interval(secs => %s)
               WHERE id = %s
               RETURNING *""",
            (lease_seconds, picked["id"]),
        )
        return await cur.fetchone()


async def _mark_sent(conn: AsyncConnection[Any], row: dict, external_ref: str) -> None:
    tenant_id = str(row["tenant_id"])
    doc_id = str(row["document_id"])
    outbox_id = str(row["id"])
    async with conn.transaction():
        await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
        await conn.execute(
            """UPDATE outbox
               SET status = 'sent',
                   external_ref = %s,
                   locked_until = NULL,
                   last_error = NULL,
                   sent_at = now()
               WHERE id = %s""",
            (external_ref, outbox_id),
        )
        await conn.execute(
            "UPDATE documents SET sync_status = 'SYNCED' WHERE id = %s",
            (doc_id,),
        )
        await write_audit_event(
            conn,
            tenant_id=tenant_id,
            actor_type="system",
            actor_id="publisher",
            action="outbox.sent",
            document_id=doc_id,
            payload={
                "outbox_id": outbox_id,
                "sink": row["sink"],
                "external_ref": external_ref,
                "idempotency_key": row["idempotency_key"],
            },
            dedup_key=f"outbox.sent:{outbox_id}",
        )


async def _mark_failure(
    conn: AsyncConnection[Any],
    row: dict,
    err_name: str,
    *,
    max_attempts: int = MAX_ATTEMPTS,
    base_backoff_seconds: int = BASE_BACKOFF_SECONDS,
) -> None:
    tenant_id = str(row["tenant_id"])
    doc_id = str(row["document_id"])
    outbox_id = str(row["id"])
    attempts = int(row["attempts"])
    is_dead = attempts >= max_attempts
    delay = base_backoff_seconds * (2 ** max(0, attempts - 1))

    async with conn.transaction():
        await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
        if is_dead:
            await conn.execute(
                """UPDATE outbox
                   SET status = 'dead',
                       locked_until = NULL,
                       last_error = %s
                   WHERE id = %s""",
                (err_name, outbox_id),
            )
            await conn.execute(
                "UPDATE documents SET sync_status = 'FAILED' WHERE id = %s",
                (doc_id,),
            )
        else:
            await conn.execute(
                """UPDATE outbox
                   SET status = 'failed',
                       locked_until = NULL,
                       last_error = %s,
                       next_attempt_at = now() + make_interval(secs => %s)
                   WHERE id = %s""",
                (err_name, delay, outbox_id),
            )
        await write_audit_event(
            conn,
            tenant_id=tenant_id,
            actor_type="system",
            actor_id="publisher",
            action="outbox.failed",
            document_id=doc_id,
            payload={
                "outbox_id": outbox_id,
                "sink": row["sink"],
                "attempts": attempts,
                "dead": is_dead,
                "error": err_name,
            },
            dedup_key=f"outbox.failed:{outbox_id}:{attempts}",
        )


async def publish_one(
    conn: AsyncConnection[Any],
    sinks: dict[str, ExportSink],
    *,
    lease_seconds: int = LEASE_SECONDS,
    max_attempts: int = MAX_ATTEMPTS,
    base_backoff_seconds: int = BASE_BACKOFF_SECONDS,
) -> bool:
    """Claim and publish one outbox row, checking sink.exists(key) before retrying."""
    row = await claim_outbox(conn, lease_seconds=lease_seconds)
    if row is None:
        return False

    sink = sinks.get(row["sink"])
    if sink is None:
        await _mark_failure(
            conn,
            row,
            "UnknownSinkError",
            max_attempts=1,
            base_backoff_seconds=base_backoff_seconds,
        )
        return True

    idem_key = row["idempotency_key"]
    if isinstance(sink, DemoNoopExportSink):
        ref = await sink.publish(row["payload"], idem_key)
        tenant_id = str(row["tenant_id"])
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            await conn.execute(
                """UPDATE outbox
                   SET status = 'skipped_demo',
                       external_ref = %s,
                       locked_until = NULL,
                       last_error = NULL,
                       sent_at = now()
                   WHERE id = %s""",
                (ref, str(row["id"])),
            )
            await conn.execute(
                "UPDATE documents SET sync_status = 'DEMO_SKIPPED' WHERE id = %s",
                (str(row["document_id"]),),
            )
            await write_audit_event(
                conn,
                tenant_id=str(row["tenant_id"]),
                actor_type="system",
                actor_id="publisher",
                action="outbox.skipped_demo",
                document_id=str(row["document_id"]),
                payload={
                    "outbox_id": str(row["id"]),
                    "sink": row["sink"],
                    "external_ref": ref,
                    "idempotency_key": idem_key,
                },
                dedup_key=f"outbox.skipped_demo:{row['id']}",
            )
        return True

    try:
        external_ref: str | None = None
        if int(row["attempts"]) > 1:
            external_ref = await sink.exists(idem_key)
        if external_ref is None:
            external_ref = await sink.publish(row["payload"], idem_key)
        await _mark_sent(conn, row, external_ref)
    except Exception as exc:
        err_name = type(exc).__name__
        logger.warning(
            "outbox_publish_failed outbox_id=%s doc_id=%s error=%s",
            row["id"],
            row["document_id"],
            err_name,
        )
        await _mark_failure(
            conn,
            row,
            err_name,
            max_attempts=max_attempts,
            base_backoff_seconds=base_backoff_seconds,
        )
    return True


class DemoNoopExportSink:
    """Demo-only dry-run sink when TALLY_URL is unset so demo outbox rows never fail."""

    name = "tally"

    async def exists(self, idempotency_key: str) -> str | None:
        return None

    async def publish(
        self,
        payload: dict[str, Any],
        idempotency_key: str,
    ) -> str:
        return f"DEMO-{idempotency_key[:12]}"


def build_sinks(settings: Settings) -> dict[str, ExportSink]:
    if settings.environment.strip().lower() == "demo" and not settings.tally_url.strip():
        return {"tally": DemoNoopExportSink()}
    return {
        "tally": TallyExportSink(
            url=settings.tally_url,
            company=settings.tally_company,
            timeout_seconds=settings.tally_timeout_seconds,
            allowed_hosts=settings.tally_allowed_hosts,
        )
    }


async def run_publisher(
    settings: Settings | None = None,
    *,
    stop_event: asyncio.Event | None = None,
    sinks: dict[str, ExportSink] | None = None,
    poll_interval: float = 0.5,
) -> None:
    """Run the outbox publisher loop as `docint_publisher` until `stop_event` is set."""
    cfg = settings or load()
    stop = stop_event or asyncio.Event()
    active_sinks = sinks or build_sinks(cfg)
    conn = await AsyncConnection.connect(cfg.database_url, autocommit=True)
    try:
        await conn.execute("SET ROLE docint_publisher")
        while not stop.is_set():
            did_work = await publish_one(conn, active_sinks)
            if not did_work:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=poll_interval)
                except TimeoutError:
                    pass
    finally:
        await conn.close()


def _install_signal_handlers(loop: asyncio.AbstractEventLoop, stop_event: asyncio.Event) -> None:
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop_event.set))


def main() -> None:
    """CLI entry point for the outbox publisher process."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    async def _run() -> None:
        stop_event = asyncio.Event()
        _install_signal_handlers(asyncio.get_running_loop(), stop_event)
        logger.info("DocInt publisher started")
        await run_publisher(stop_event=stop_event)

    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    try:
        asyncio.run(_run(), loop_factory=loop_factory)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
