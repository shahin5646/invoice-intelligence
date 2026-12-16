"""Fake services so the graph can be tested without OCR, a model or business tables."""
import asyncio
import uuid

from app.graph.builder import LIMITS, Policy, build_graph
from app.graph.runner import run_job


class Fake:
    def __init__(self, **options):
        self.log, self.tasks, self.outcomes, self.options = [], {}, [], options

    def hit(self, name):
        self.log.append(name)
        pending = self.options.get("fail", {}).get(name)
        if pending:
            raise pending.pop(0)

    async def preprocess(self, s):
        self.hit("preprocess")
        return {}

    async def read(self, s):
        self.hit("read")
        return {"ocr_key": "o"}

    async def classify(self, s):
        self.hit("classify")
        return {"doc_type": self.options.get("doc_type", "invoice"), "jurisdiction": "IN-GST"}

    async def extract(self, s):
        self.hit("extract")
        if self.options.get("hang", 0):
            self.options["hang"] -= 1
            await asyncio.sleep(5)
        return {"extraction_id": "e1"}

    async def validate(self, s):
        self.hit("validate")
        return {"verdict": {"flags": [], "hard": self.options.get("hard", False),
                            "needs_approver": self.options.get("approver", False)}}

    async def escalate_read(self, s):
        self.hit("escalate_read")
        return {}

    async def create_review_task(self, s, round_, level):
        self.hit("create_review_task")
        task_id = f"{s['doc_id']}:{round_}"
        self.tasks[task_id] = level
        return task_id

    async def load_outcome(self, task_id):
        self.hit("apply_review")
        base = {"decision": "approve", "unresolved_hard": False, "needs_approver": False}
        return {**base, **(self.outcomes.pop(0) if self.outcomes else {})}

    async def finalize(self, s):
        self.hit("finalize")
        return not (self.options.get("dup", False) and self.log.count("finalize") == 1)

    async def reject(self, s):
        self.hit("reject")

    async def quarantine(self, s, node, error):
        self.log.append(f"quarantine({node})")


class Case:
    """One document moving through a graph built on the given checkpointer."""

    def __init__(self, checkpointer, policy=Policy(), limits=LIMITS, **options):
        self.fake = Fake(**options)
        self.graph = build_graph(self.fake, policy, checkpointer, limits=limits, backoff=0.01)
        self.doc = str(uuid.uuid4())

    async def go(self, kind, task=None, run_no=1):
        job = {"document_id": self.doc, "tenant_id": "t", "run_no": run_no, "kind": kind,
               "payload": {"task_id": f"{self.doc}:{task}" if task else None}}
        document = {"file_key": "f", "status": "PROCESSING", "current_run": run_no}
        await run_job(self.graph, job, document)

    def count(self, name):
        return self.fake.log.count(name)
