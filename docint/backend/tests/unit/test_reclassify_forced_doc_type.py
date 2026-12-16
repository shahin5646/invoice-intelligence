"""Unit test for forced_doc_type on reclassify -> run_job."""

import asyncio
import json

from app.graph.runner import run_job


class _FakeSnap:
    def __init__(self):
        self.values = {}
        self.tasks = []
        self.next = ()


class _FakeGraph:
    def __init__(self):
        self.invoked_states: list[dict] = []

    async def aget_state(self, cfg):
        return _FakeSnap()

    async def ainvoke(self, state, cfg, durability="sync"):
        self.invoked_states.append(state)


def test_run_job_passes_forced_doc_type_from_reclassify_payload():
    graph = _FakeGraph()
    job = {
        "document_id": "doc-1",
        "tenant_id": "tenant-1",
        "run_no": 2,
        "kind": "process",
        "payload": {"doc_type": "invoice"},
    }
    doc = {"file_key": "t/doc-1/doc.pdf", "current_run": 2, "status": "QUEUED"}

    asyncio.run(run_job(graph, job, doc))

    assert len(graph.invoked_states) == 1
    assert graph.invoked_states[0]["forced_doc_type"] == "invoice"
    assert json.dumps(graph.invoked_states[0])
