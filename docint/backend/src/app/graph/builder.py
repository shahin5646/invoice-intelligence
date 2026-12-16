"""Per-document workflow. Business I/O lives in `svc`, so the wiring is testable with fakes."""
from dataclasses import dataclass
from typing import NotRequired, TypedDict

from langgraph.errors import NodeError, NodeTimeoutError
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, RetryPolicy, TimeoutPolicy, interrupt


class DocState(TypedDict):
    doc_id: str
    tenant_id: str
    file_key: str                       # storage key, never bytes
    run_no: int
    ocr_key: NotRequired[str]
    qr_key: NotRequired[str]
    ocr_disabled_scan: NotRequired[bool]
    forced_doc_type: NotRequired[str]
    doc_type: NotRequired[str]
    jurisdiction: NotRequired[str]
    extraction_id: NotRequired[str]
    verdict: NotRequired[dict]          # {"flags": [...], "hard": bool, "needs_approver": bool}
    escalated: NotRequired[bool]
    task_id: NotRequired[str]
    review_round: NotRequired[int]
    level: NotRequired[int]             # 1 reviewer, 2 approver
    decision: NotRequired[dict]         # {"decision", "unresolved_hard", "needs_approver"}
    conflict: NotRequired[bool]         # duplicate business key found at finalize


@dataclass(frozen=True)
class Policy:
    auto_approve: bool = False          # student edition: everything is reviewed
    escalation: bool = False


# node -> (max attempts, seconds per attempt). The document's retry table is this dict.
# "read" enforces its 240s OCR budget after acquiring _ocr_sem in GraphServices.read;
# 540s here is only a node-level deadlock ceiling below JOB_DEADLINE (600s).
LIMITS = {
    "preprocess": (2, 120), "read": (2, 540), "classify": (3, 30), "extract": (4, 90),
    "validate": (3, 30), "escalate_read": (3, 120), "create_review_task": (3, 30),
    "apply_review": (3, 30), "finalize": (3, 30), "reject": (3, 30),
}
# These quarantine on final failure. The others fail the job, which later resumes in place,
# so a human decision is never thrown away.
QUARANTINE_ON_FAILURE = {"preprocess", "read", "classify", "extract", "validate", "escalate_read"}


def is_transient(exc: Exception) -> bool:
    # NodeTimeoutError does not subclass TimeoutError, so name it explicitly.
    if isinstance(exc, (NodeTimeoutError, TimeoutError, ConnectionError)):
        return True
    if type(exc).__name__ == "SandboxError":
        code = getattr(exc, "code", None)
        reason = str(getattr(exc, "reason", ""))
        if code == "timeout":
            return True
        # Windows STATUS_CONTROL_C_EXIT (0xC000013A) from console signal/shutdown
        if code == "crash" and "3221225786" in reason:
            return True
    if type(exc).__name__ in {"APIConnectionError", "APITimeoutError", "OperationalError"}:
        return True
    status = getattr(exc, "status_code", None)
    return status is not None and (status in (408, 429) or status >= 500)


def build_graph(svc, policy: Policy, checkpointer, limits: dict = LIMITS, backoff: float = 2.0):
    async def preprocess(s: DocState):  return await svc.preprocess(s)
    async def read(s: DocState):        return await svc.read(s)
    async def classify(s: DocState):    return await svc.classify(s)      # OCR text only
    async def extract(s: DocState):     return await svc.extract(s)
    async def validate(s: DocState):    return await svc.validate(s)

    async def escalate_read(s: DocState):
        return {**await svc.escalate_read(s), "escalated": True}

    async def create_review_task(s: DocState):
        round_ = s.get("review_round", 0) + 1
        level, d = s.get("level", 1), s.get("decision")
        second_sign = d and d["needs_approver"] and not d["unresolved_hard"]
        if second_sign or s.get("conflict") or s.get("doc_type") == "contract":
            level = 2
        task_id = await svc.create_review_task(s, round_, level)           # upsert
        return {"task_id": task_id, "review_round": round_, "level": level}

    async def await_review(s: DocState):
        # Re-runs from the top on resume: nothing with side effects before interrupt().
        interrupt({"task_id": s["task_id"]})
        return {}

    async def apply_review(s: DocState):
        # Read only. The Review API already wrote the corrections and audit events.
        return {"decision": await svc.load_outcome(s["task_id"]), "conflict": False}

    async def finalize(s: DocState):
        ok = await svc.finalize(s)       # one transaction: keys, status, outbox, audit
        return {"conflict": not ok}

    async def reject(s: DocState):
        await svc.reject(s)
        return {}

    async def quarantine(s: DocState, error: NodeError):
        await svc.quarantine(s, error.node, repr(error.error))
        return Command(goto=END)

    def after_read(s: DocState):
        return "create_review_task" if s.get("ocr_disabled_scan") else "classify"

    def after_classify(s: DocState):
        return "extract" if s["doc_type"] == "invoice" else "create_review_task"

    def after_validate(s: DocState):
        v = s["verdict"]
        if v["hard"] and policy.escalation and not s.get("escalated"):
            return "escalate_read"
        if policy.auto_approve and not v["flags"] and not v["hard"] and not v["needs_approver"]:
            return "finalize"
        return "create_review_task"

    def after_review(s: DocState):
        d = s["decision"]
        if d["decision"] == "reject":
            return "reject"
        if d["unresolved_hard"] or (d["needs_approver"] and s["level"] < 2):
            return "create_review_task"
        return "finalize"

    def after_finalize(s: DocState):
        return "create_review_task" if s["conflict"] else END

    b = StateGraph(DocState)
    for fn in (preprocess, read, classify, extract, validate, escalate_read,
               create_review_task, apply_review, finalize, reject):
        attempts, seconds = limits[fn.__name__]
        extra = {"error_handler": quarantine} if fn.__name__ in QUARANTINE_ON_FAILURE else {}
        b.add_node(fn.__name__, fn, timeout=TimeoutPolicy(run_timeout=seconds),
                   retry_policy=RetryPolicy(max_attempts=attempts, initial_interval=backoff,
                                            retry_on=is_transient), **extra)
    b.add_node("await_review", await_review)            # no retry, no timeout

    b.add_edge(START, "preprocess")
    b.add_edge("preprocess", "read")
    b.add_conditional_edges("read", after_read, ["classify", "create_review_task"])
    b.add_conditional_edges("classify", after_classify, ["extract", "create_review_task"])
    b.add_edge("extract", "validate")
    b.add_conditional_edges("validate", after_validate,
                            ["escalate_read", "finalize", "create_review_task"])
    b.add_edge("escalate_read", "validate")
    b.add_edge("create_review_task", "await_review")
    b.add_edge("await_review", "apply_review")
    b.add_conditional_edges("apply_review", after_review,
                            ["reject", "create_review_task", "finalize"])
    b.add_conditional_edges("finalize", after_finalize, ["create_review_task", END])
    b.add_edge("reject", END)
    return b.compile(checkpointer=checkpointer)
