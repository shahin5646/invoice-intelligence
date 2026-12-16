"""Structured, redacted per-document tracing, stage metrics (P4.1), and webhook alerts (P3.3)."""

import json
import logging
import urllib.request
from collections import defaultdict
from typing import Any

from app.extraction.egress import check_remote_service_egress

trace_logger = logging.getLogger("docint.trace")

SAFE_TRACE_KEYS = frozenset(
    {
        "trace_id",
        "tenant_id",
        "doc_id",
        "run_no",
        "job_id",
        "node",
        "stage",
        "status",
        "latency_ms",
        "input_tokens",
        "output_tokens",
        "model",
        "prompt_version",
        "schema_version",
        "count",
        "error_class",
        "langfuse_enabled",
    }
)

_STAGE_STATS: dict[str, dict[str, float | int]] = defaultdict(
    lambda: {"count": 0, "total_ms": 0.0, "max_ms": 0.0, "input_tokens": 0, "output_tokens": 0}
)


def reset_stage_metrics() -> None:
    _STAGE_STATS.clear()


def get_stage_metrics_summary() -> dict[str, dict[str, float | int]]:
    out: dict[str, dict[str, float | int]] = {}
    for stage, st in _STAGE_STATS.items():
        cnt = int(st["count"])
        out[stage] = {
            "count": cnt,
            "avg_ms": round(float(st["total_ms"]) / cnt, 2) if cnt else 0.0,
            "max_ms": round(float(st["max_ms"]), 2),
            "input_tokens": int(st["input_tokens"]),
            "output_tokens": int(st["output_tokens"]),
        }
    return out


def mask_trace_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Allow only non-sensitive telemetry keys; redact everything else."""
    masked: dict[str, Any] = {}
    for key, value in payload.items():
        if key in SAFE_TRACE_KEYS:
            masked[key] = value
        else:
            masked[key] = "[REDACTED]"
    return masked


def emit_trace_event(
    *,
    tenant_id: str,
    doc_id: str,
    run_no: int,
    node: str,
    latency_ms: float | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Emit one redacted structured trace event keyed by `tenant:doc:run`."""
    raw: dict[str, Any] = {
        "trace_id": f"{tenant_id}:{doc_id}:{run_no}",
        "tenant_id": tenant_id,
        "doc_id": doc_id,
        "run_no": run_no,
        "node": node,
    }
    if latency_ms is not None:
        raw["latency_ms"] = round(latency_ms, 2)
    if extra:
        raw.update(extra)
    safe = mask_trace_payload(raw)

    st = _STAGE_STATS[node]
    st["count"] = int(st["count"]) + 1
    if latency_ms is not None:
        ms = round(latency_ms, 2)
        st["total_ms"] = float(st["total_ms"]) + ms
        st["max_ms"] = max(float(st["max_ms"]), ms)
    if isinstance(safe.get("input_tokens"), int):
        st["input_tokens"] = int(st["input_tokens"]) + int(safe["input_tokens"])
    if isinstance(safe.get("output_tokens"), int):
        st["output_tokens"] = int(st["output_tokens"]) + int(safe["output_tokens"])

    trace_logger.info(json.dumps(safe, sort_keys=True))
    return safe


def send_alert_webhook(
    webhook_url: str,
    payload: dict[str, Any],
    *,
    allowed_hosts: tuple[str, ...] | list[str] | None = None,
    timeout_s: float = 5.0,
) -> bool:
    """Send a redacted operational alert (DLQ/quarantine) via HTTP POST, subject to egress guard."""
    if not webhook_url:
        return False
    check_remote_service_egress(webhook_url, allowed_hosts=allowed_hosts, service="alert")
    safe = mask_trace_payload(payload)
    body = json.dumps(safe, sort_keys=True).encode("utf-8")
    req = urllib.request.Request(
        webhook_url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return 200 <= getattr(resp, "status", 200) < 300
    except Exception as exc:
        trace_logger.warning("alert webhook delivery failed (%s)", type(exc).__name__)
        return False
