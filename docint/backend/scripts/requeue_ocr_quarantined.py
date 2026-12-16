"""Requeue documents falsely QUARANTINED by OCR sandbox timeouts or Windows console crashes.

Dry-run by default; pass ``--apply`` to update rows and enqueue ``process`` jobs.
Pass ``--ids`` to reset specific document IDs (e.g. for WORKER_SLOTS=1 vs 2 timing runs)
without re-uploading duplicates. Real security/validation quarantines are untouched.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

_OCR_FALSE_QUARANTINE_RE = re.compile(
    r"^read:\s*SandboxError\(['\"](?:timeout\b|crash\b.*3221225786)",
    re.IGNORECASE,
)
ACTIVE_JOB_STATUSES = ("queued", "running")


def _synthetic_sha256s() -> frozenset[str]:
    src_dir = Path(__file__).resolve().parents[1] / "src"
    if str(src_dir) not in sys.path:
        sys.path.insert(0, str(src_dir))
    from app.extraction.egress import synthetic_sample_sha256s

    return synthetic_sample_sha256s()


def refuse_if_synthetic_digest(sha256_bytes: bytes | memoryview | None, doc_id: object) -> None:
    """Raise RuntimeError if a queued document matches any synthetic sample SHA-256."""
    if not sha256_bytes:
        return
    digest = bytes(sha256_bytes).hex()
    if digest in _synthetic_sha256s():
        raise RuntimeError(
            f"Refusing to enqueue synthetic sample doc_id={doc_id} (sha256={digest[:12]})"
        )


def is_ocr_false_quarantine(failure_reason: str | None) -> bool:
    """Return True only for OCR sandbox timeout or Windows console-exit (3221225786) crashes."""
    if not failure_reason:
        return False
    return bool(_OCR_FALSE_QUARANTINE_RE.match(failure_reason.strip()))


def parse_ids_arg(raw_ids: list[str] | None) -> list[str]:
    """Flatten comma/whitespace-separated UUID arguments into a clean list."""
    if not raw_ids:
        return []
    out: list[str] = []
    for item in raw_ids:
        for part in item.split(","):
            cleaned = part.strip()
            if cleaned:
                out.append(cleaned)
    return out


def _default_dsn() -> str:
    return (
        os.environ.get("DATABASE_URL")
        or os.environ.get("TEST_DSN")
        or "postgresql://postgres:postgres@127.0.0.1:5432/docint"
    )


def requeue_ocr_quarantined(
    dsn: str,
    *,
    apply: bool = False,
    doc_ids: list[str] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Find (and optionally requeue) OCR-quarantined documents, or specific ``doc_ids``.

    Returns ``(matched_or_applied, skipped)`` where each skipped entry includes ``skip_reason``.
    """
    target_ids = parse_ids_arg(doc_ids)
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            if target_ids:
                cur.execute(
                    """SELECT id, tenant_id, current_run, status, failure_reason, created_at, sha256
                       FROM documents
                       WHERE id = ANY(%s::uuid[])
                       ORDER BY created_at ASC""",
                    (target_ids,),
                )
                candidates = cur.fetchall()
            else:
                cur.execute(
                    """SELECT id, tenant_id, current_run, status, failure_reason, created_at, sha256
                       FROM documents
                       WHERE status = 'QUARANTINED'
                       ORDER BY created_at ASC"""
                )
                rows = cur.fetchall()
                candidates = [row for row in rows if is_ocr_false_quarantine(row["failure_reason"])]

            matched: list[dict] = []
            skipped: list[dict] = []
            for row in candidates:
                if apply:
                    refuse_if_synthetic_digest(row.get("sha256"), row["id"])
                cur.execute(
                    """SELECT id, status FROM jobs
                       WHERE document_id = %s
                         AND kind = 'process'
                         AND status = ANY(%s)
                       ORDER BY id DESC
                       LIMIT 1""",
                    (row["id"], list(ACTIVE_JOB_STATUSES)),
                )
                active = cur.fetchone()
                if active is not None:
                    skipped.append(
                        {
                            **row,
                            "skip_reason": (
                                f"active process job {active['id']} has status {active['status']!r}"
                            ),
                        }
                    )
                else:
                    matched.append(row)

        if not apply or not matched:
            return matched, skipped

        with conn.transaction():
            for row in matched:
                doc_id = row["id"]
                tenant_id = row["tenant_id"]
                new_run = int(row["current_run"]) + 1
                conn.execute(
                    "SELECT set_config('app.tenant_id', %s, true)",
                    (str(tenant_id),),
                )
                if target_ids:
                    conn.execute(
                        """UPDATE documents
                           SET status = 'QUEUED',
                               current_run = %s,
                               failure_reason = NULL
                           WHERE id = %s""",
                        (new_run, doc_id),
                    )
                else:
                    conn.execute(
                        """UPDATE documents
                           SET status = 'QUEUED',
                               current_run = %s,
                               failure_reason = NULL
                           WHERE id = %s AND status = 'QUARANTINED'""",
                        (new_run, doc_id),
                    )
                conn.execute(
                    """INSERT INTO jobs (tenant_id, document_id, run_no, kind, dedup_key)
                       SELECT %s, %s, %s, 'process', %s
                       WHERE NOT EXISTS (
                           SELECT 1 FROM jobs
                           WHERE document_id = %s
                             AND kind = 'process'
                             AND status = ANY(%s)
                       )
                       ON CONFLICT (dedup_key) DO NOTHING""",
                    (
                        tenant_id,
                        doc_id,
                        new_run,
                        f"process:{doc_id}:{new_run}",
                        doc_id,
                        list(ACTIVE_JOB_STATUSES),
                    ),
                )
    return matched, skipped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn", default=_default_dsn(), help="Postgres DSN")
    parser.add_argument(
        "--ids",
        nargs="+",
        default=None,
        help="Optional document UUIDs (space or comma separated) to reset to QUEUED",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply updates and enqueue jobs (default is dry-run)",
    )
    args = parser.parse_args(argv)

    matched, skipped = requeue_ocr_quarantined(args.dsn, apply=args.apply, doc_ids=args.ids)
    mode = "APPLIED" if args.apply else "DRY-RUN"
    print(f"[{mode}] {len(matched)} document(s) matched, {len(skipped)} skipped.")
    for row in matched:
        print(
            f"  doc_id={row['id']} status={row['status']} run={row['current_run']} "
            f"created_at={row['created_at']} reason={row['failure_reason']!r}"
        )
    for row in skipped:
        print(f"  SKIPPED doc_id={row['id']} reason={row['skip_reason']}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    raise SystemExit(main())
