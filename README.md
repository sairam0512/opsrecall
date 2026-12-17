# OpsRecall — Incident Response AI Agent Powered by Hindsight

**OpsRecall** is an on-call Site Reliability Engineering (SRE) agent that learns from every production outage using [Hindsight](https://github.com/vectorize-io/hindsight) persistent memory.

When production breaks at 3:00 AM, stateless LLM assistants give generic textbook checklists—often suggesting actions like *"restart the pods"* or *"run FLUSHDB"* that previously made outages worse. **OpsRecall** uses Hindsight's `retain()`, `recall()`, and `reflect()` primitives to remember past incidents, root causes, runbook win/loss outcomes, and hard-won anti-pattern traps so engineers cut Mean Time to Recovery (MTTR) from 45 minutes to under 6 minutes.

---

## Architecture

```text
Incoming Prod Alert (PagerDuty / Slack / Custom Stack Trace)
                     │
         ┌───────────┴───────────┐
         ▼                       ▼
  Stateless Baseline     OpsRecall Memory Pipeline
  (No Memory Context)      1. Hindsight.recall(bank_id, query, budget)
         │                 2. Hindsight.reflect(bank_id, synthesis_query)
         ▼                 3. Groq LLM (qwen/qwen3-32b or openai/gpt-oss-120b)
  Generic SRE Advice              │
  (45m MTTR, risky steps)         ▼
                         Memory-Grounded Diagnosis
                         • Exact historical root cause & INC refs
                         • Proven Runbook ID + safe CLI commands
                         • Red "DO NOT DO" anti-pattern warnings
                         • Service Owner to page (6m MTTR)
                                  │
                     ┌────────────┴────────────┐
                     ▼                         │
         Post-Mortem Resolution Form           │
         Hindsight.retain(content, context,    │
                          timestamp) ──────────┘ (Live Learning Loop)
```

---

## How Hindsight Memory Is Used

OpsRecall treats [Hindsight](https://hindsight.vectorize.io/) as a first-class operational memory layer inside `app/memory_service.py`:

1. **`retain()` — Institutional Knowledge Ingestion:** Every resolved incident post-mortem, Slack war-room lesson, and runbook outcome (success or failure) is retained with structured `context` (`postmortem:<service>`) and ISO-8601 `timestamp` so Hindsight builds temporal entity-level memory across months of incidents.
2. **`recall()` — Multi-Strategy Incident Retrieval:** On every incoming alert, OpsRecall queries Hindsight (`budget="low" | "mid" | "high"`) to pull past outages matching the service, error signature, and deployment context—even when wording differs.
3. **`reflect()` — Cross-Incident Pattern Synthesis:** Before calling the reasoning LLM, OpsRecall runs `reflect()` so Hindsight synthesizes recurring failure chains, deprecated runbooks, and dangerous actions to avoid across multiple historical incidents.

Every `retain()`, `recall()`, and `reflect()` call is logged in real time in the **Hindsight Bank & Telemetry** tab inside the UI.

---

## Quick Start

### 1. Install Dependencies
```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt
```

### 2. Configure API Keys (Optional at Boot — Can Also Connect in UI)
Copy `.env.example` to `.env`:
```bash
copy .env.example .env
```
Add your keys:
- `HINDSIGHT_API_KEY` from [Hindsight Cloud](https://ui.hindsight.vectorize.io) (or point `HINDSIGHT_BASE_URL=http://localhost:8888` for self-hosted open-source Hindsight).
- `GROQ_API_KEY` from [Groq Console](https://groq.com/) (uses `qwen/qwen3-32b` or `openai/gpt-oss-120b`).

> You can also launch immediately without keys and paste them live via the **⚙ Connect Keys** button in the top-right corner of the UI.

### 3. Run OpsRecall
```bash
python run.py
```
Open **http://127.0.0.1:8000** in your browser.

---

## 60-Second Walkthrough (Demonstrating the Learning Curve)

1. **Day 1 (0 Memories):** Click **Day 1 · Empty (0)**, select **`ALT-901` (Checkout API 503 Storm & PgBouncer Saturation)**, and click **⚡ Run Stateless vs. Hindsight**. Both sides produce generic advice.
2. **Month 3 (10 Retained Post-Mortems):** Click **Month 3 · Seed Full History (10)** and watch OpsRecall immediately transform:
   - Warns **DO NOT restart `checkout-service` pods** (citing the thundering-herd storm from `INC-1042` & failed runbook `RB-02` in `INC-1089`).
   - Recommends proven runbook **`RB-07`** and exact SQL/LaunchDarkly commands.
   - Cuts estimated MTTR from **45m → 4m**.
3. **Live Learning Loop (Unseen Incident):** Select **`ALT-905` (`[NEW UNSEEN]` Fraud Scorer gRPC `DEADLINE_EXCEEDED`)** and triage it → OpsRecall has no memory yet. Switch to **🧠 Teach Agent**, click **✨ Auto-Fill Live Demo Post-Mortem (`INC-1205` / `RB-31`)**, click **💾 Retain Post-Mortem into Hindsight**, then click **⚡ Re-Triage ALT-905 Now**—and watch OpsRecall immediately recall `RB-31`, `OMP_NUM_THREADS=4`, and warn against scaling HPA above 8 pods!

---

## Running Automated Tests

```bash
pytest -v
```

---

## Tech Stack
- **Memory Layer:** [Vectorize Hindsight](https://github.com/vectorize-io/hindsight) (`hindsight-client` SDK — `retain`, `recall`, `reflect`)
- **LLM Inference:** [Groq](https://groq.com/) (`qwen/qwen3-32b`, `openai/gpt-oss-120b`) with resilient JSON & reasoning-tag handling
- **Backend:** Python 3.11+, FastAPI, Uvicorn, Pydantic v2
- **Frontend:** Vanilla ES6 + Custom Dark SRE Dashboard (zero build step)
