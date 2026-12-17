# 3-Minute YouTube Demo Video Script & Titles

> **Recording Checklist:** 1080p screen recording (OBS / Loom / QuickTime), increase terminal/editor font size, close unrelated tabs & notifications, keep narration conversational (don't read stiffly word-for-word), upload publicly to **YouTube** (never Google Drive).

---

## 5 High-Performing YouTube Titles (Pick One)

1. `My AI Incident Bot Suggested FLUSHDB—So I Gave It Persistent Memory`
2. `Stateless LLM vs. Hindsight Memory: Live 3 AM Production Outage Test`
3. `I Built an On-Call SRE Agent That Learns From Every Outage (Hindsight + Groq)`
4. `Why Stateless AI Fails in DevOps—and How Hindsight Fixed Our Triage Agent`
5. `Watch This AI Agent Learn a Brand-New Production Outage in 10 Seconds`

---

## 3-Minute Demo Script (With Screen Cues)

### 0:00 – 0:30 | Quick Intro (30 sec)
**[SCREEN CUE: Show OpsRecall running at `http://127.0.0.1:8000` with optional webcam corner. Highlight the top bar showing Hindsight + Groq connected.]**

> "Hey everyone, I'm [YOUR NAME], and I built **OpsRecall**—an on-call incident response agent powered by **Hindsight** persistent memory and **Groq**.
>
> Most AI coding and ops assistants are stateless: they read your stack trace, give generic textbook advice, and forget everything the moment the incident ends. OpsRecall actually remembers every past outage, which runbooks worked, and—most importantly—which 'obvious' fixes made production worse."

---

### 0:30 – 1:00 | Show the Problem Without Memory (30 sec)
**[SCREEN CUE: Click `Day 1 · Empty (0)` at the top bar. Select `ALT-901` (Checkout API 503 Storm & PgBouncer Pool Saturation) in the left queue. Click `⚡ Run Stateless vs. Hindsight`. Point to the left Stateless card.]**

> "Let's simulate a real 3 AM P1 alert: Checkout API is throwing 38% 503 errors and PgBouncer hit `max_client_conn`.
>
> Right now our memory bank is empty—Day 1. When we triage this without memory, the stateless LLM gives textbook guesses: *restart checkout pods, check DB CPU, bump pool size.* Confidence is 42%, estimated recovery is 45 minutes.
>
> Here's the catch: on this stack, restarting checkout pods during PgBouncer saturation actually causes a thundering-herd retry storm that extends downtime by 30 minutes. A stateless bot has no idea."

---

### 1:00 – 2:30 | Live Demo: Hindsight Recall, Reflect & Real-Time Retain (90 sec)
**[SCREEN CUE: Click `Month 3 · Seed Full History (10)`. Watch the right card update immediately. Scroll down briefly to show the red `DO NOT DO` banner, `RB-07`, and the `Hindsight Memory Trace` (`recall()` + `reflect()`).]**

> "Now let's fast-forward three months by seeding 10 historical post-mortems into Hindsight via `retain()`.
>
> Look at the right side now on the exact same alert. OpsRecall calls `Hindsight.recall()` and `Hindsight.reflect()` in `app/agent.py`:
> - First, a red **DO NOT DO** warning: *do not restart checkout pods—deprecated runbook `RB-02` caused a thundering-herd storm in `INC-1042` and `INC-1089`.*
> - Second, it pins the root cause to `payments-worker`'s `enable_async_ledger_backfill` flag, recommends proven runbook **`RB-07`**, gives the exact SQL command to drain idle transactions, and tells you to page Priya Nair. Estimated MTTR drops from **45 minutes down to 4 minutes**.
> - And right underneath, engineers can inspect the exact `recall()` memories and `reflect()` synthesis so they can verify every claim."

**[SCREEN CUE: Click `ALT-905` (`[NEW UNSEEN]` Fraud Scorer gRPC `DEADLINE_EXCEEDED`) and click `⚡ Run Stateless vs. Hindsight` -> show `0 memories recalled`. Then click `🧠 Teach Agent` tab -> click `✨ Auto-Fill Live Demo Post-Mortem` -> click `💾 Retain Post-Mortem into Hindsight` -> click `⚡ Re-Triage ALT-905 Now`.]**

> "Even cooler—watch live learning on a brand-new outage it has never seen before. `ALT-905` is an ONNX Runtime thread contention timeout on `fraud-scorer`. On the first run, OpsRecall honestly reports zero matching memories.
>
> Now imagine we fix it and log the post-mortem (`INC-1205`): root cause is missing `OMP_NUM_THREADS`, fix is runbook `RB-31`, and warning is *do not scale HPA past 8 pods or you'll OOMKill the GPUs.* We hit **Retain into Hindsight**—and immediately re-triage `ALT-905`.
>
> Five seconds later, OpsRecall recalls `INC-1205`, recommends `RB-31`, and puts up the exact HPA OOMKill warning."

**[SCREEN CUE: Briefly click `🔍 Hindsight Bank & Telemetry` tab and/or flash `app/memory_service.py` showing `client.retain`, `client.recall`, `client.reflect`.]**

> "Under the hood in `app/memory_service.py`, every `retain()`, `recall()`, and `reflect()` call is logged in live telemetry, and our sidebar even tracks runbook win/loss rates—showing `RB-07` at 100% and deprecated `RB-02` at 0%."

---

### 2:30 – 3:00 | Wrap-Up & Key Takeaway (30 sec)
**[SCREEN CUE: Return to the side-by-side comparison screen showing `-91%` MTTR saved.]**

> "The biggest thing that surprised me building OpsRecall is that **negative memory**—remembering what *failed* or made an outage worse—is often more valuable than remembering what worked. Pairing Hindsight's `retain`, `recall`, and `reflect` primitives with transparent memory traces turns an LLM from a risky guesswork bot into real institutional memory for on-call teams.
>
> The full code is linked below—check out OpsRecall and Hindsight, and thanks for watching!"
