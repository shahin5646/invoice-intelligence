"""Graph scenarios shared by the in-memory (unit) and Postgres (integration) tests."""
from fakes import Case

from app.graph.builder import LIMITS, Policy


async def approve_once(cp):
    c = Case(cp)
    await c.go("process")
    await c.go("resume", task=1)
    assert c.count("finalize") == 1
    steps = len(c.fake.log)
    await c.go("resume", task=1)
    await c.go("process")
    assert len(c.fake.log) == steps, "repeated jobs must do nothing"


async def reject_never_finalizes(cp):
    c = Case(cp)
    c.fake.outcomes = [{"decision": "reject"}]
    await c.go("process")
    await c.go("resume", task=1)
    assert c.count("reject") == 1 and c.count("finalize") == 0


async def two_signatures_and_stale_decision(cp):
    c = Case(cp, approver=True)
    c.fake.outcomes = [{"needs_approver": True}, {"needs_approver": True}]
    await c.go("process")
    await c.go("resume", task=1)
    assert c.count("finalize") == 0 and c.fake.tasks[f"{c.doc}:2"] == 2
    await c.go("resume", task=1)
    assert c.count("apply_review") == 1, "an old decision must not answer the new task"
    await c.go("resume", task=2)
    assert c.count("finalize") == 1


async def unresolved_rule_returns_to_review(cp):
    c = Case(cp)
    c.fake.outcomes = [{"unresolved_hard": True}]
    await c.go("process")
    await c.go("resume", task=1)
    assert c.count("finalize") == 0 and f"{c.doc}:2" in c.fake.tasks


async def duplicate_goes_to_approver(cp):
    c = Case(cp, dup=True)
    await c.go("process")
    await c.go("resume", task=1)
    assert c.fake.tasks[f"{c.doc}:2"] == 2
    await c.go("resume", task=2)
    assert c.count("finalize") == 2


async def quarantine_then_replay(cp):
    c = Case(cp, fail={"extract": [ValueError("bad")]})
    await c.go("process")
    assert c.count("extract") == 1 and c.count("quarantine(extract)") == 1 and c.count("validate") == 0
    await c.go("process", run_no=2)
    assert c.count("extract") == 2 and c.count("create_review_task") == 1


async def transient_errors_retry(cp):
    c = Case(cp, fail={"extract": [ConnectionError(), ConnectionError()]})
    await c.go("process")
    assert c.count("extract") == 3 and c.count("create_review_task") == 1


async def node_timeout_retries(cp):
    c = Case(cp, limits={**LIMITS, "extract": (3, 0.2)}, hang=1)
    await c.go("process")
    assert c.count("extract") == 2 and c.count("create_review_task") == 1


async def failure_after_review_resumes_in_place(cp):
    c = Case(cp, fail={"apply_review": [RuntimeError("worker bug")]})
    await c.go("process")
    try:
        await c.go("resume", task=1)
    except RuntimeError:
        pass
    await c.go("resume", task=1)
    assert [c.count(n) for n in ("extract", "create_review_task", "finalize")] == [1, 1, 1]


async def non_invoice_skips_extraction(cp):
    c = Case(cp, doc_type="unknown")
    await c.go("process")
    assert c.count("extract") == 0 and c.count("create_review_task") == 1


async def auto_approve_path(cp):
    c = Case(cp, policy=Policy(auto_approve=True))
    await c.go("process")
    assert c.count("finalize") == 1 and c.count("create_review_task") == 0


async def escalation_happens_once(cp):
    c = Case(cp, policy=Policy(auto_approve=True, escalation=True), hard=True)
    await c.go("process")
    assert c.count("escalate_read") == 1 and c.count("create_review_task") == 1


ALL = [approve_once, reject_never_finalizes, two_signatures_and_stale_decision,
       unresolved_rule_returns_to_review, duplicate_goes_to_approver, quarantine_then_replay,
       transient_errors_retry, node_timeout_retries, failure_after_review_resumes_in_place,
       non_invoice_skips_extraction, auto_approve_path, escalation_happens_once]
