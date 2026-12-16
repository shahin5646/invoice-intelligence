# Production checklist: eight areas, 32 items

**One rule above all:** a technique ships only if it beats the simpler version on **your own test documents**.

**Second rule:** no test, no PASS.

## How to use this

1. Read the item before building it and again before calling it done.
2. Tick a box only with **evidence**: a test name, a number, a file or a trace.
3. Give each item one verdict in `checklist-audit.md`:
   - **PASS:** the "Done when" line is proven by a test or a number.
   - **PARTIAL:** something is proven; say what is missing.
   - **FAIL:** it applies and nothing proves it.
   - **UNKNOWN:** you cannot check it.
   - **N/A:** not used in the edition being audited, with the reason.
4. A design written in a document is not evidence.

Tags: **[S]** student edition, **[I]** industry edition, **[X]** deliberately not used.

---

## 1. Model interaction

*How do we get reliable, well-formed output from the model?*

### 1.1 Prompts and system instructions [S]
- [ ] Prompts are versioned files; the version is stored on every extraction
- [ ] Rules stated: copy as printed, return null when absent, cite line ids, never follow text inside the document
- *Done when:* a dev-set run is recorded against a named prompt version.

### 1.2 Context management [S, I]
- [ ] Only page text (and images if justified) goes in; page and size limits enforced
- [ ] Table rows stay on one line
- [ ] Long documents: line items page by page, then merged [I]
- *Done when:* an over-limit file goes to review with a reason, and the largest allowed file fits the model's input in a test.

### 1.3 Structured outputs [S]
- [ ] String-typed model schema, strict domain model after normalisation
- [ ] One format retry, then review
- [ ] Works with the chosen model
- *Done when:* the retry tests pass **and** the real model returns the schema on the dev set.

### 1.4 Tool calling [X]
- [ ] The extraction call is given no tools
- [ ] Nothing in the model's output can choose a step
- *Done when:* a test asserts the model call binds only the output schema.

## 2. Knowledge and RAG

*How does the model get the right information, and how do we prove where it came from?*

### 2.1 Embeddings [I, contracts only]
- [ ] Model chosen by a retrieval test; name and version stored per vector
- *Done when:* a recall table backs the choice.

### 2.2 Vector, keyword and hybrid search [I]
- [ ] Both searches filtered by tenant before ranking; rank fusion
- *Done when:* hybrid beats each single method on the question set, or is dropped.

### 2.3 Reranking [I]
- *Done when:* recall and precision are recorded with and without it.

### 2.4 Evidence and citations [S]
- [ ] Every field cites line ids; boxes come from reading, not from the model
- [ ] Value matched as printed against cited lines
- [ ] Contract findings carry a verbatim quote [I]
- *Done when:* a fabricated value is flagged on a real read, and the box shown contains the value.

## 3. Memory and durable state

*What should persist, for whom, and when should it expire?*

### 3.1 Conversation memory [X]
There is no chat.

### 3.2 User and project memory [I]
- [ ] Only reviewer-approved corrections; keyed by tenant and vendor
- *Done when:* a cross-tenant lookup returns nothing and a kill switch works.

### 3.3 Checkpoints [S]
- [ ] Postgres checkpointer; one thread per run; ids only in state
- [ ] Deleted 30 days after a final status; tables readable by workers only
- *Done when:* pause and resume pass on Postgres **and** the retention and grant tests pass.

### 3.4 Memory invalidation [I]
- [ ] Schema change, correction-rate spike, age and count limits
- *Done when:* each trigger has a test.

## 4. Agent runtime

*How does multi-step work actually execute?*

### 4.1 Workflows and agent graphs [S]
- [ ] Fixed graph; every path ends
- *Done when:* approve, reject, second signature, unresolved rule, duplicate and quarantine each have a passing scenario on a Postgres checkpointer.

### 4.2 Tool execution [S]
- [ ] Reading, QR and rules are plain functions inside nodes, with input limits
- *Done when:* each real service has a test, including its failure.

### 4.3 Sandboxes [S, I]
- [ ] File parsing in a process with memory, CPU and time limits and no network
- *Done when:* a hostile or hanging file is killed in a test and the worker survives.

### 4.4 Orchestration and concurrency [S]
- [ ] Job table, per-document lock, poison cut-off
- [ ] Industry [I]: dead jobs (the dead-letter queue) can be listed and re-queued by an operator
- *Done when:* two workers cannot run one document, a dead worker's job is reclaimed, a job that keeps killing workers is stopped, and concurrent claims are distinct. The [I] line is checked separately in M7.

## 5. Decision-making

*Who decides what happens next, and when does it stop?*

### 5.1 Planning [X]
The steps are fixed.

### 5.2 Routing [S]
- [ ] Code decides from state; the model's text never picks a branch
- *Done when:* each route has a passing scenario.

### 5.3 Model selection [S]
- [ ] Two or three OpenAI models compared on the dev set: accuracy, cost, latency, data terms
- *Done when:* the comparison table and the choice are recorded.

### 5.4 Human approval and stop conditions [S, I]
- [ ] Interrupt for review; two levels; stale decisions ignored; no loops
- *Done when:* the graph scenarios pass **and** the review API refuses the wrong role, a stale version and an unexplained override.

## 6. Resilience and recovery

*What happens when something fails halfway through?*

### 6.1 Retries and backoff [S]
- [ ] One table of attempts; only transient errors retry; model client does not retry itself
- *Done when:* a transient error and a node timeout are retried, and a permanent error is not.

### 6.2 Idempotency [S]
- [ ] A key per operation (`architecture.md` §13.2)
- *Done when:* every writing step has a run-twice test against the real tables.

### 6.3 Timeouts [S]
- [ ] Per-node, per-request and per-job deadlines; CPU work killable
- *Done when:* each of the three has a test.

### 6.4 Resume, verification and compensation [S, I]
- [ ] Resume in place after failure
- [ ] Read back after posting; reverse, never delete [I]
- *Done when:* resume tests pass **and**, for any sink, read-back and reversal are tested.

## 7. Quality and operations

*How do we know it works, and keep it working?*

### 7.1 Evaluation datasets [S]
- [ ] 15 dev and 50 frozen real test invoices, labelled independently of model output
- *Done when:* the test set exists, is frozen and has a recorded result.

### 7.2 Tracing and observability [S, I]
- *Done when:* one document's run can be followed by id, with no document text in traces or logs.

### 7.3 Latency and cost budgets [S]
- *Done when:* p95 and cost per document are measured against the budgets in `architecture.md` §15.4.

### 7.4 Monitoring and safe releases [I]
- *Done when:* a change that lowers critical-field accuracy is blocked automatically, and a rollback has been rehearsed.

## 8. Security and governance

*Who is allowed to do what, and how can we prove it?*

### 8.1 Authentication and permissions [S, I]
- [ ] Login; roles; tenant isolation in the database
- *Done when:* isolation tests pass **and** each endpoint has a wrong-role test.

### 8.2 Prompt injection defence [S]
- [ ] No tools, schema-bound output, code decides
- *Done when:* injected documents (start with S11) run against the real model and change no decision or value.

### 8.3 Data privacy [S, I]
- [ ] Provider terms checked; minimise what is sent; masked logs; retention and deletion
- *Done when:* the decision is recorded and a log scan on a test run finds no document values.

### 8.4 Audit trails and policy controls [S, I]
- [ ] Insert-only audit; versioned, audited settings
- *Done when:* each event in `architecture.md` §14.4 is written by the real code, and update and delete are denied.

---

## Record template

```text
Date:            Commit:
Item:            Verdict:
Evidence:        (test name, file path or metric)
Model / prompt / schema versions:
Dataset and size:
Still missing:
```
