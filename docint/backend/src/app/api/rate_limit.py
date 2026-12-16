"""In-process sliding-window rate limiter and daily free-tier circuit breakers (P2.3)."""
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

_BUCKETS: dict[str, deque[float]] = defaultdict(deque)


def reset_rate_limits() -> None:
    """Clear rate-limit buckets (for tests)."""
    _BUCKETS.clear()


def check_rate_limit(key: str, *, max_per_minute: int, now: float | None = None) -> None:
    """Raise HTTP 429 if `key` exceeds `max_per_minute` requests in the last 60s."""
    if max_per_minute <= 0:
        return
    ts = time.monotonic() if now is None else now
    cutoff = ts - 60.0
    q = _BUCKETS[key]
    while q and q[0] <= cutoff:
        q.popleft()
    if len(q) >= max_per_minute:
        raise HTTPException(status_code=429, detail="Rate limit exceeded; please retry shortly")
    q.append(ts)


def client_rate_key(request: Request | None, user_id: str) -> str:
    ip = request.client.host if (request is not None and request.client is not None) else "unknown"
    return f"{user_id}:{ip}"


async def check_global_daily_caps(
    conn, *, global_daily_doc_cap: int, daily_llm_spend_cap_usd: float
) -> None:
    """Enforce global daily document cap and optional LLM spend circuit breaker."""
    if global_daily_doc_cap > 0:
        row = await (
            await conn.execute(
                "SELECT count(*) AS cnt FROM documents WHERE created_at >= date_trunc('day', now())"
            )
        ).fetchone()
        cnt = row["cnt"] if isinstance(row, dict) else (row[0] if row else 0)
        if cnt >= global_daily_doc_cap:
            raise HTTPException(status_code=429, detail="Global daily document quota reached")

    if daily_llm_spend_cap_usd > 0:
        spend_row = await (
            await conn.execute(
                """SELECT COALESCE(SUM((payload->>'cost_usd')::double precision), 0.0) AS spend
                   FROM audit_log
                   WHERE action = 'extraction.created'
                     AND ts >= date_trunc('day', now())
                     AND payload ? 'cost_usd'"""
            )
        ).fetchone()
        spend = spend_row["spend"] if isinstance(spend_row, dict) else (spend_row[0] if spend_row else 0.0)
        if float(spend) >= daily_llm_spend_cap_usd:
            raise HTTPException(status_code=429, detail="Daily LLM spend circuit breaker tripped")
