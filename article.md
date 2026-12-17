# My Stateless SRE Bot Suggested FLUSHDB, So I Added Hindsight

At 3:08 AM, when your checkout API is throwing 38% HTTP 503s and PgBouncer has 214 waiting clients, the worst possible thing an on-call assistant can tell you is *"restart the checkout pods."* On our stack, restarting pods during a PgBouncer saturation event multiplies connection handshakes by 3x and triggers a thundering-herd retry storm that turns a four-minute fix into a thirty-minute outage.

Yet every stateless LLM I tested gave that exact advice. When I threw a Redis `OOM command not allowed when used memory > 'maxmemory'` stack trace at a vanilla model, it helpfully suggested running `FLUSHDB`—an action that would wipe 48,000 active shopping carts and JWT refresh sessions. Stateless models know generic SRE textbooks; they have zero memory of what broke your specific production environment last month, which runbook actually worked, or which "obvious" fix made things catastrophically worse.

So I built **OpsRecall**, an incident response agent backed by [Hindsight](https://github.com/vectorize-io/hindsight) persistent memory and fast Groq inference (`qwen/qwen3-32b` and `openai/gpt-oss-120b`), designed to learn from every production outage and surface both winning runbooks and hard-won "DO NOT DO" warnings before an engineer touches the terminal.

## How OpsRecall Hangs Together

OpsRecall is a FastAPI service (`app/main.py`) with a single-page SRE mission control UI (`static/`). Rather than replacing our existing alert pipeline with an opaque chatbot, I built the core workflow around a side-by-side comparison: every incoming alert runs through **both** a stateless LLM baseline and the Hindsight-grounded memory pipeline simultaneously.

```text
Incoming Prod Alert (Service + Recent Deploy + Stack Trace)
                         │
           ┌─────────────┴─────────────┐
           ▼                           ▼
   Stateless Baseline          OpsRecall + Hindsight
   (Zero Memory Context)         1. Hindsight.recall(bank_id, query, budget)
           │                     2. Hindsight.reflect(bank_id, synthesis_query)
           ▼                     3. Groq LLM (structured JSON diagnosis)
   Generic SRE Advice                  │
   (45m MTTR, risky steps)             ▼
                               Memory-Grounded Triage
                               • Root cause citing past INC-IDs
                               • Proven runbook + safe CLI steps
                               • Red "DO NOT DO" anti-pattern warnings
                               • Service owner to page (4–6m MTTR)
                                       │
                         ┌─────────────┴─────────────┐
                         ▼                           │
             Post-Mortem Resolution Form             │
             Hindsight.retain(content, context,      │
                              timestamp, tags) ──────┘ (Live Learning Loop)
```

*[Screenshot placeholder: Insert tight PNG screenshot of OpsRecall side-by-side Stateless vs. Hindsight triage for `ALT-901` here]*

The stack stays intentionally minimal:
- **Memory layer:** [Hindsight](https://hindsight.vectorize.io/) via `hindsight-client` (`retain`, `recall`, `reflect`) scoped to an operational memory bank (`opsrecall-prod-sre`).
- **Reasoning layer:** Groq API running `qwen/qwen3-32b` (or `openai/gpt-oss-120b`) with strict JSON extraction and retry logic.
- **Live telemetry & analytics:** Every `retain()`, `recall()`, and `reflect()` call records latency, bank ID, and match counts into an inspector panel, alongside a runbook reliability board tracking worked vs. failed runbooks across incidents.

## Why Naive RAG Wasn't Enough—And Why Hindsight Fit

My first instinct was to dump old post-mortems into a flat vector store and run cosine similarity on stack traces. That broke down fast for three operational reasons:

1. **Incidents are temporal and multi-hop.** A PgBouncer outage in August (`INC-1042`) might introduce runbook `RB-07`, while a second outage in October (`INC-1089`) deprecates `RB-02` after a responder accidentally ran it and worsened the storm. Flat chunk retrieval returns both equally without synthesizing that `RB-02` is now known-bad.
2. **Negative knowledge matters more than positive knowledge.** In incident response, knowing what *not* to do (`DO NOT run FLUSHDB`, `DO NOT scale Kafka replicas during a rebalance storm`, `DO NOT scale GPU HPA past 8 pods`) saves more money than generic troubleshooting steps.
3. **Post-mortems must feed back immediately.** If an engineer fixes a brand-new failure mode at 2 PM, the agent needs to remember that exact lesson if a secondary wave hits at 2:05 PM—without waiting for an overnight re-indexing job.

Understanding [what agent memory actually requires](https://vectorize.io/what-is-agent-memory) pushed me to adopt Hindsight's three-primitive API (`retain`, `recall`, `reflect`) instead of bolting on another RAG pipeline.

## Inside the Code: Retain, Recall, and Reflect in Practice

All memory operations live in `app/memory_service.py` and are orchestrated by `IncidentResponseAgent` in `app/agent.py`.

### 1. Retaining Structured Post-Mortems with Temporal Context

When an engineer resolves an outage, OpsRecall formats the incident into a high-signal operational record—explicitly preserving `Root Cause`, `Resolution Steps`, `Runbook Outcome (WORKED/FAILED)`, and `DO NOT / What Made It Worse`—and pushes it into Hindsight with `context`, ISO-8601 `timestamp`, `document_id`, and service `tags`:

```python
# app/memory_service.py
tags = [str(meta["service"])] if meta.get("service") else None
str_meta = {str(k): str(v) for k, v in meta.items() if v is not None} or None

self._call_with_supported_kwargs(
    client.retain,
    bank_id=self.cfg.hindsight_bank_id,
    content=content,
    context=context,           # e.g. "postmortem:checkout-service"
    timestamp=ts,              # ISO-8601 incident timestamp
    document_id=mem_id,        # e.g. "INC-1205" for clean idempotency
    metadata=str_meta,
    tags=tags,
)
```

Passing `document_id` ensures re-ingesting an updated post-mortem doesn't duplicate stale memories, while `context` and `timestamp` let [Hindsight's memory engine](https://hindsight.vectorize.io/) anchor facts chronologically instead of treating every post-mortem as timeless static text.

### 2. Two-Stage Retrieval: `recall()` + `reflect()` Before the LLM Reasons

On an incoming alert, `IncidentResponseAgent.triage_compare()` first runs the stateless baseline with zero memory, then executes Hindsight `recall()` (with a configurable token `budget` of `low`, `mid`, or `high`) followed by `reflect()` to synthesize cross-incident patterns before asking Groq for the final structured diagnosis:

```python
# app/agent.py
recall_query = (
    f"Production alert on {alert.service}: {alert.title}. "
    f"Recent deploy: {alert.recent_deploy or 'none'}. "
    f"Errors: {alert.error_logs[:450]}"
)
recalled_memories, hindsight_mode = self.memory.recall(
    query=recall_query,
    budget=alert.budget,
    limit=5,
)

reflect_query = (
    f"Based on past incidents for {alert.service} and similar error signatures "
    f"({alert.title}), what root causes, proven runbooks, and dangerous actions to avoid "
    f"should the on-call engineer know right now?"
)
reflection_summary, _ = self.memory.reflect(
    query=reflect_query,
    recalled_memories=recalled_memories,
    budget=alert.budget,
)
```

Separating `recall()` and `reflect()` paid off immediately in the UI: engineers never blindly trust an AI answer during a P1 outage. Because OpsRecall renders both the raw recalled incident cards (`INC-1042`, `INC-1089`, relevance score, date) and the `reflect()` synthesis right underneath the diagnosis, the on-call responder can verify *why* the agent recommended a specific command in five seconds.

*[Screenshot placeholder: Insert PNG screenshot of the Hindsight Memory Trace (`recall()` + `reflect()`) and Live Telemetry tab here]*

### 3. Handling Reasoning Tags and JSON Mode Quirks on Fast Open Models

Running fast open-weight models like `qwen/qwen3-32b` on Groq is blazingly quick for incident triage, but strict JSON/tool-calling can fail if a model emits `<think>...</think>` blocks or wraps output in markdown fences. In `app/llm_service.py`, I added a small parser and a two-attempt fallback so a formatting quirk never crashes triage during an outage:

```python
# app/llm_service.py
def _strip_think_and_extract_json(raw_text: str) -> dict[str, Any]:
    """Handles Qwen3 `<think>` blocks and markdown code fences safely."""
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL).strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        brace_start = cleaned.find("{")
        brace_end = cleaned.rfind("}")
        if brace_start != -1 and brace_end != -1 and brace_end > brace_start:
            cleaned = cleaned[brace_start : brace_end + 1]
    return json.loads(cleaned)
```

If `response_format={"type": "json_object"}` triggers a provider error on a given model, `_call_groq_json()` automatically retries without the strict format flag and parses the extracted JSON object cleanly.

## Concrete Before-and-After Results

Testing OpsRecall across five realistic PayStream Core production alerts showed the exact gap between stateless triage and memory-backed triage:

| Production Alert | Stateless LLM (No Memory) | OpsRecall + Hindsight Memory |
| :--- | :--- | :--- |
| **`ALT-901`** Checkout 503 + PgBouncer `max_client_conn` | Suggests restarting `checkout-service` pods (dangerous!). Confidence: **42%**, Est. MTTR: **45m**. | Recalls `INC-1042` & `INC-1089`. Warns **DO NOT restart pods (thundering herd)** & flags `RB-02` deprecated. Recommends **`RB-07`** (disable `enable_async_ledger_backfill` + terminate idle-in-txn > 30s). Confidence: **97%**, Est. MTTR: **4m**. |
| **`ALT-902`** Redis OOM `maxmemory` + Auth p99 > 4.6s | Suggests running `FLUSHDB` (wipes 48k active sessions!). Est. MTTR: **45m**. | Recalls `INC-1104` & `INC-1164`. Explicitly blocks `FLUSHDB` and `KEYS *`. Recommends **`RB-12`** (`SCAN` + `UNLINK` on `idempotency:v2:*`). Est. MTTR: **4m**. |
| **`ALT-903`** Kafka `CommitFailedException` lag > 490k | Suggests scaling consumer replicas immediately (worsens rebalances!). Est. MTTR: **45m**. | Recalls `INC-1118` & `INC-1179`. Warns against adding replicas or resetting offsets. Recommends **`RB-19`** (suspend `bq-hourly-reconcile`, raise `max.poll.interval.ms=600000`). Est. MTTR: **9m**. |
| **`ALT-905`** Unseen ONNX gRPC `DEADLINE_EXCEEDED` | Generic HPA scale-up advice (causes GPU OOMKill!). | **Before post-mortem:** 0 recalled memories (honestly reports novel outage). **5 seconds after retaining `INC-1205`:** immediately recalls **`RB-31`** (`OMP_NUM_THREADS=4`, `MAX_BATCH_SIZE=16`) and warns **DO NOT scale HPA > 8 pods**. |

The `ALT-905` test is my favorite part of the system. Seeing the agent honestly admit *"no prior memory matches this failure pattern"*, retaining a single five-line post-mortem through `Hindsight.retain()`, and watching it immediately warn against an HPA OOMKill cascade on the very next alert proves the memory loop is doing real engineering work—not prompt-stuffed theater.

## Four Honest Lessons Learned

1. **Service-name overlap causes sneaky false recalls if you aren't careful.** During end-to-end testing, an unseen `fraud-scorer` ONNX gRPC timeout initially matched an older Redis OOM incident (`INC-1104`) simply because `fraud-scorer` had leaked Redis keys two months earlier. Tightening error-signature matching and keeping service metadata separate from failure-mode phrases eliminated the false positive immediately.
2. **Store failed fixes as first-class fields, not buried prose.** Putting `DO NOT / What Made It Worse` and `Runbook Outcome: FAILED` directly into the retained memory structure dramatically improved how consistently the agent surfaced anti-pattern warnings during `reflect()`.
3. **Show the memory trace or engineers won't trust the output.** An SRE woken up at 3 AM will never run a database termination command just because an AI sounded confident. Rendering the recalled `INC-XXXX` references, dates, and `reflect()` reasoning right below the recommendation turns a black-box suggestion into verifiable institutional memory.
4. **Build defensive SDK adapters early.** Wrapping `hindsight-client` calls with signature inspection (`inspect.signature`) and a clean JSON parser around `qwen/qwen3-32b` kept the pipeline resilient across SDK upgrades and model quirks.

---

OpsRecall is open source and ready to run locally with [Hindsight](https://github.com/vectorize-io/hindsight) (Cloud or self-hosted Docker) and Groq. If you're building developer tools or agent workflows, check out the [Hindsight documentation](https://hindsight.vectorize.io/) and tools like **Code.in** for speeding up your engineering loop.

If you've ever watched an on-call bot confidently recommend the exact command that caused last quarter's post-mortem, give persistent agent memory a try—your 3 AM self will thank you.
