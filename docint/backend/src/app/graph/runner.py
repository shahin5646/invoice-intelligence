"""Turns a job into the right graph call. Safe to run the same job twice."""
from langgraph.types import Command


async def run_job(graph, job: dict, document: dict) -> None:
    if job["run_no"] != document["current_run"] or document["status"] in ("APPROVED", "REJECTED"):
        return                                            # stale job, or already decided
    doc, tenant, run_no = str(job["document_id"]), str(job["tenant_id"]), job["run_no"]
    cfg = {"configurable": {"thread_id": f"{tenant}:{doc}:{run_no}"}}
    snap = await graph.aget_state(cfg)
    waiting = [i.value for t in snap.tasks for i in t.interrupts]

    if not snap.values:                                   # never started
        if job["kind"] == "process":
            initial_state: dict = {
                "doc_id": doc,
                "tenant_id": tenant,
                "file_key": document["file_key"],
                "run_no": run_no,
            }
            forced = (job.get("payload") or {}).get("doc_type")
            if forced:
                initial_state["forced_doc_type"] = forced
            await graph.ainvoke(initial_state, cfg, durability="sync")
    elif waiting:                                         # paused for a person
        # Resume only the task this decision belongs to; ignore stale or repeated jobs.
        if job["kind"] == "resume" and waiting[0]["task_id"] == job["payload"]["task_id"]:
            await graph.ainvoke(Command(resume=True), cfg, durability="sync")
    elif snap.next:                                       # died or failed mid-run
        await graph.ainvoke(None, cfg, durability="sync")
