"""Unit tests for deadlines, audit validation, and worker configuration."""

import asyncio
from unittest.mock import MagicMock, patch

import pytest

from app.audit import AUDIT_ACTIONS, write_audit_event
from app.extraction.model import make_chat_model
from app.graph.builder import LIMITS
from app.jobs.worker import JOB_DEADLINE


def test_deadlines_match_spec():
    assert JOB_DEADLINE == 600
    assert all(seconds > 0 and seconds < JOB_DEADLINE for _, seconds in LIMITS.values())
    with patch("app.extraction.model.init_chat_model", return_value=MagicMock()) as mock_init:
        make_chat_model("openai", "gpt-5-mini")
        mock_init.assert_called_once_with(
            "gpt-5-mini", model_provider="openai", max_retries=0, timeout=60.0
        )


def test_audit_writer_validates_inputs():
    async def run():
        conn = MagicMock()
        with pytest.raises(ValueError, match="actor_type"):
            await write_audit_event(
                conn,
                tenant_id="t1",
                actor_type="bot",
                actor_id="x",
                action="document.received",
            )
        with pytest.raises(ValueError, match="audit action"):
            await write_audit_event(
                conn,
                tenant_id="t1",
                actor_type="system",
                actor_id="worker",
                action="unknown.event",
            )
        with pytest.raises(ValueError, match="missing required payload keys"):
            await write_audit_event(
                conn,
                tenant_id="t1",
                actor_type="model",
                actor_id="gpt-5-mini",
                action="extraction.created",
                payload={"model": "gpt-5-mini"},
            )

    asyncio.run(run())
    assert "document.received" in AUDIT_ACTIONS
    assert "memory.written" in AUDIT_ACTIONS
