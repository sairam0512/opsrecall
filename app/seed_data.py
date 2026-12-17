"""Realistic production incident history, runbooks, and live alerts for PayStream Core.

Staged into Phase 1 (early history) and Phase 2 (deep institutional memory & anti-patterns)
so teams can demonstrate OpsRecall's learning curve:
  - Day 1 (0 memories): generic SRE guesses
  - Week 4 (Phase 1 — 5 memories): recalls past root causes & runbooks
  - Month 3 (Phase 1+2 — 10 memories): recalls subtle traps, failed fixes, owners & exact CLI commands
"""

from __future__ import annotations

from app.models import AlertInput, PostMortemInput


PHASE_1_POSTMORTEMS: list[PostMortemInput] = [
    PostMortemInput(
        incident_id="INC-1042",
        title="Checkout API 503 Storm & PgBouncer max_client_conn Exhaustion",
        service="checkout-service",
        severity="P1-CRITICAL",
        root_cause=(
            "payments-worker v2.14.0 enabled `enable_async_ledger_backfill` which held open "
            "idle-in-transaction connections for 90s+, saturating pgbouncer-primary (max_client_conn=1200) "
            "and starving checkout-service pool."
        ),
        resolution_steps=(
            "Toggle LaunchDarkly flag `enable_async_ledger_backfill=false`; "
            "Run `SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE state='idle in transaction' "
            "AND now() - state_change > interval '30 seconds';`; "
            "Verify pgbouncer-primary active clients drop below 400."
        ),
        runbook_id="RB-07 (PgBouncer Saturation & Idle Txn Drain)",
        runbook_worked=True,
        what_made_it_worse=(
            "Restarting checkout-service pods during PgBouncer saturation triggered a thundering-herd "
            "connection retry storm that extended downtime by 29 minutes."
        ),
        owner="Priya Nair (@priya-db / Core Storage Team)",
        mttr_minutes=6,
        timestamp="2026-08-19T03:14:00Z",
    ),
    PostMortemInput(
        incident_id="INC-1104",
        title="Redis Session Cluster OOM & Auth Latency Spike (p99 > 4.2s)",
        service="redis-session-cluster",
        severity="P1-CRITICAL",
        root_cause=(
            "fraud-scorer v3.8.2 wrote `idempotency:v2:*` keys to redis-session-cluster without setting an EX/TTL, "
            "filling all 32GB maxmemory over 72 hours and causing `OOM command not allowed` write rejections on auth-gateway."
        ),
        resolution_steps=(
            "Execute targeted cleanup script `scripts/redis_unlink_no_ttl.py --prefix idempotency:v2: --batch 2000`; "
            "Hotfix fraud-scorer to enforce `EX 86400` on idempotency keys; "
            "Confirm Redis used_memory drops below 65% and auth-gateway p99 returns under 120ms."
        ),
        runbook_id="RB-12 (Targeted Redis No-TTL Key Unlink)",
        runbook_worked=True,
        what_made_it_worse=(
            "NEVER run `FLUSHDB` or `FLUSHALL` on redis-session-cluster — an engineer ran FLUSHDB during an earlier "
            "alert and wiped 48,200 active shopping carts and JWT refresh sessions, costing $140k in lost GMV."
        ),
        owner="Marcus Chen (@mchen-infra / Edge Platform)",
        mttr_minutes=8,
        timestamp="2026-09-07T14:42:00Z",
    ),
    PostMortemInput(
        incident_id="INC-1118",
        title="Kafka Ledger Consumer Lag > 450k & Rebalance Storm",
        service="kafka-ledger-consumer",
        severity="P2-HIGH",
        root_cause=(
            "End-of-hour BigQuery reconciliation batch locked the `ledger_settlements` sink table for 6+ minutes, "
            "causing consumers to exceed `max.poll.interval.ms` (300000ms) and enter an infinite CommitFailedException rebalance loop."
        ),
        resolution_steps=(
            "Pause `cronjob/bq-hourly-reconcile` via `kubectl patch cronjob bq-hourly-reconcile -p '{\"spec\":{\"suspend\":true}}'`; "
            "Update consumer config `max.poll.interval.ms=600000` and `max.poll.records=100`; "
            "Allow existing 12 consumer pods to stabilize and drain lag."
        ),
        runbook_id="RB-19 (Kafka Rebalance & Sink Lock Recovery)",
        runbook_worked=True,
        what_made_it_worse=(
            "Scaling kafka-ledger-consumer replicas from 12 to 32 triggered continuous group rebalances and "
            "tripled lag instead of draining it."
        ),
        owner="Elena Rostova (@erostova / Streaming Data)",
        mttr_minutes=11,
        timestamp="2026-09-24T22:08:00Z",
    ),
    PostMortemInput(
        incident_id="INC-1131",
        title="Payment Webhook 502 Bad Gateway After Envoy Ingress Reload",
        service="payments-api",
        severity="P1-CRITICAL",
        root_cause=(
            "After migrating from NGINX to Envoy ingress, Envoy's default `upstream_idle_timeout` (65s) exceeded "
            "payments-api Gunicorn `--keep-alive 5` timeout, creating TCP close race conditions and `reset reason: connection termination` 502s."
        ),
        resolution_steps=(
            "Set Gunicorn `--keep-alive 75` in `deploy/payments-api/values-prod.yaml` (must be strictly > Envoy 65s idle timeout); "
            "Roll out payments-api canary and verify Envoy `upstream_cx_destroy_remote_with_active_rq` drops to zero."
        ),
        runbook_id="RB-24 (Envoy/Gunicorn Keep-Alive Alignment)",
        runbook_worked=True,
        what_made_it_worse=(
            "Restarting Envoy ingress pods dropped all in-flight Stripe webhook TLS connections and caused duplicate payment retries."
        ),
        owner="David Okafor (@dokafor / Payments Core)",
        mttr_minutes=5,
        timestamp="2026-10-03T18:55:00Z",
    ),
    PostMortemInput(
        incident_id="INC-1140",
        title="Auth Gateway JWKS Fetch Timeout & Token Verification Failures",
        service="auth-gateway",
        severity="P2-HIGH",
        root_cause=(
            "External IdP rate-limited JWKS endpoint after auth-gateway pods cold-started simultaneously without "
            "shared Redis JWKS caching."
        ),
        resolution_steps=(
            "Enable `JWKS_REDIS_CACHE_ENABLED=true` and `JWKS_CACHE_TTL_SEC=3600`; "
            "Switch auth-gateway to stale-while-revalidate fallback keys until IdP 429 window clears."
        ),
        runbook_id="RB-15 (Auth JWKS Stale-While-Revalidate Fallback)",
        runbook_worked=True,
        what_made_it_worse=(
            "Cycling all auth-gateway pods at once amplified the 429 rate-limit storm against the IdP."
        ),
        owner="Marcus Chen (@mchen-infra / Edge Platform)",
        mttr_minutes=7,
        timestamp="2026-10-12T09:30:00Z",
    ),
]


PHASE_2_POSTMORTEMS: list[PostMortemInput] = [
    PostMortemInput(
        incident_id="INC-1089",
        title="Repeat Checkout 503 Outage — Failed Runbook RB-02 (Pod Restart) vs Working RB-07",
        service="checkout-service",
        severity="P1-CRITICAL",
        root_cause=(
            "Secondary occurrence of pgbouncer-primary exhaustion triggered by `payments-worker` batch backfill job. "
            "Initial responder ran deprecated runbook RB-02 (rolling restart of checkout-service) which failed."
        ),
        resolution_steps=(
            "Aborted RB-02 rolling restart; applied RB-07 (`enable_async_ledger_backfill=false` + terminate idle-in-txn > 30s); "
            "Added alert rule correlating `payments-worker` deploys with `pgbouncer_pools_cl_waiting > 50`."
        ),
        runbook_id="RB-02 (Checkout Rolling Restart — DEPRECATED)",
        runbook_worked=False,
        what_made_it_worse=(
            "Runbook RB-02 is explicitly DEPRECATED for PgBouncer 503 storms: rolling restarts multiply connection handshakes by 3x."
        ),
        owner="Priya Nair (@priya-db / Core Storage Team)",
        mttr_minutes=19,
        timestamp="2026-10-21T02:45:00Z",
    ),
    PostMortemInput(
        incident_id="INC-1152",
        title="Slack War-Room Note: PgBouncer Pool Tune & Read-Replica Pinning",
        service="checkout-service",
        severity="P2-HIGH",
        root_cause=(
            "Confirmed during war-room review that `checkout-service` pricing lookups were accidentally hitting "
            "pgbouncer-primary instead of `pgbouncer-ro-replica` whenever `DB_READ_SPLIT=false` in canary manifests."
        ),
        resolution_steps=(
            "Verify `DB_READ_SPLIT=true` in Helm values alongside RB-07; "
            "Keep `pgbouncer_default_pool_size=80` per database and never exceed `max_connections=300` on RDS primary."
        ),
        runbook_id="RB-07 (PgBouncer Saturation & Idle Txn Drain)",
        runbook_worked=True,
        what_made_it_worse=(
            "Bumping RDS `max_connections` above 300 without resizing `work_mem` caused OOM killer on the primary Postgres instance in staging."
        ),
        owner="Priya Nair (@priya-db / Core Storage Team)",
        mttr_minutes=4,
        timestamp="2026-10-29T16:12:00Z",
    ),
    PostMortemInput(
        incident_id="INC-1164",
        title="Redis Keyspace Audit: Second Idempotency Leak Pattern",
        service="redis-session-cluster",
        severity="P2-HIGH",
        root_cause=(
            "New promo-engine endpoint reused `redis-session-cluster` for `idempotency:v2:promo:*` keys with TTL=-1, "
            "repeating the exact INC-1104 OOM signature."
        ),
        resolution_steps=(
            "Ran RB-12 (`redis_unlink_no_ttl.py --prefix idempotency:v2: --batch 2000`); "
            "Moved promo idempotency keys to dedicated `redis-ephemeral-cache` with `volatile-lru` policy."
        ),
        runbook_id="RB-12 (Targeted Redis No-TTL Key Unlink)",
        runbook_worked=True,
        what_made_it_worse=(
            "Running `KEYS *` in production Redis froze the single-threaded event loop for 14 seconds — always use `SCAN` with `UNLINK`, never `KEYS` or `DEL`."
        ),
        owner="Marcus Chen (@mchen-infra / Edge Platform)",
        mttr_minutes=5,
        timestamp="2026-11-05T11:20:00Z",
    ),
    PostMortemInput(
        incident_id="INC-1179",
        title="Kafka Consumer Lag Spike During Month-End Ledger Snapshot",
        service="kafka-ledger-consumer",
        severity="P2-HIGH",
        root_cause=(
            "Month-end BigQuery reconciliation snapshot overlapped with peak US settlement window, reproducing INC-1118 CommitFailedException rebalance storm."
        ),
        resolution_steps=(
            "Applied RB-19 immediately: suspended `bq-hourly-reconcile`, verified `max.poll.interval.ms=600000`, "
            "and drained 520k backlog in 9 minutes without scaling replicas."
        ),
        runbook_id="RB-19 (Kafka Rebalance & Sink Lock Recovery)",
        runbook_worked=True,
        what_made_it_worse=(
            "Do NOT trigger manual consumer group offset reset — ledger requires strict exactly-once settlement accounting."
        ),
        owner="Elena Rostova (@erostova / Streaming Data)",
        mttr_minutes=9,
        timestamp="2026-11-18T23:40:00Z",
    ),
    PostMortemInput(
        incident_id="INC-1188",
        title="Envoy 502 Regression After Payments-API Base Image Upgrade",
        service="payments-api",
        severity="P1-CRITICAL",
        root_cause=(
            "Docker base image upgrade reset Gunicorn entrypoint flags, silently reverting `--keep-alive` back to default 2s "
            "against Envoy's 65s idle timeout."
        ),
        resolution_steps=(
            "Re-applied RB-24 (`--keep-alive 75`) in Dockerfile CMD and added CI startup assertion checking keep-alive >= 75."
        ),
        runbook_id="RB-24 (Envoy/Gunicorn Keep-Alive Alignment)",
        runbook_worked=True,
        what_made_it_worse=(
            "Disabling Envoy retries hid 502 alerts temporarily while dropping 6% of merchant webhook callbacks."
        ),
        owner="David Okafor (@dokafor / Payments Core)",
        mttr_minutes=4,
        timestamp="2026-11-28T15:05:00Z",
    ),
]


SAMPLE_ALERTS: list[AlertInput] = [
    AlertInput(
        alert_id="ALT-901",
        title="Checkout API 503 Storm & PgBouncer Pool Saturation",
        severity="P1-CRITICAL",
        service="checkout-service",
        environment="prod-us-east-1",
        recent_deploy="payments-worker v2.19.3 deployed 18m ago (enabled async ledger backfill batch)",
        error_logs=(
            "2026-12-17T03:08:11Z ERROR checkout-service [req=9f41c] HTTP 503 Service Unavailable (error_rate=38.4%)\n"
            "psycopg2.OperationalError: server closed the connection unexpectedly\n"
            "pgbouncer-primary WARN: no more connections allowed (max_client_conn=1200, cl_waiting=214)\n"
            "postgres-primary metric: idle_in_transaction_sessions=168 (oldest=112s)"
        ),
    ),
    AlertInput(
        alert_id="ALT-902",
        title="Redis Session Cluster OOM & Auth Latency p99 > 4.6s",
        severity="P1-CRITICAL",
        service="redis-session-cluster",
        environment="prod-us-east-1",
        recent_deploy="fraud-scorer v3.11.0 rolled out 3 days ago (new idempotency key writer)",
        error_logs=(
            "2026-12-17T14:22:09Z ERROR auth-gateway redis.exceptions.ResponseError: "
            "OOM command not allowed when used memory > 'maxmemory' (32.0GB / 32.0GB)\n"
            "redis-session-cluster INFO keyspace: keys=14,820,411 expires=412,900 (97.2% keys have NO TTL!)\n"
            "auth-gateway p99_latency=4610ms (SLO=150ms), checkout login failures spiking"
        ),
    ),
    AlertInput(
        alert_id="ALT-903",
        title="Kafka Ledger Consumer Lag > 490,000 & Rebalance Loop",
        severity="P2-HIGH",
        service="kafka-ledger-consumer",
        environment="prod-us-east-1",
        recent_deploy="No recent app deploy; bq-hourly-reconcile cron started 12m ago",
        error_logs=(
            "2026-12-17T22:14:03Z ERROR kafka-ledger-consumer org.apache.kafka.clients.consumer.CommitFailedException: "
            "Offset commit cannot be completed since the group has already rebalanced and assigned the partitions to another member.\n"
            "consumer_group=ledger-settlements-v2 lag=492,810 (rebalances_last_10m=14)\n"
            "bq_sink_write_latency_ms=342000 (exceeded max.poll.interval.ms=300000)"
        ),
    ),
    AlertInput(
        alert_id="ALT-904",
        title="Payments API Webhook 502 Bad Gateway Spike After Deploy",
        severity="P1-CRITICAL",
        service="payments-api",
        environment="prod-eu-west-1",
        recent_deploy="payments-api v4.8.0 (Python 3.12 base image refresh) deployed 9m ago",
        error_logs=(
            "2026-12-17T16:41:52Z WARN envoy-ingress [stripe-webhook-route] HTTP 502 Bad Gateway (rate=7.8%)\n"
            "upstream connect error or disconnect/reset before headers. reset reason: connection termination\n"
            "envoy metric: upstream_cx_destroy_remote_with_active_rq=842/min\n"
            "payments-api pods healthy (CPU 24%, Mem 41%), TLS certs valid until 2027-06"
        ),
    ),
    AlertInput(
        alert_id="ALT-905",
        title="[NEW UNSEEN] Fraud Scorer gRPC DEADLINE_EXCEEDED on Model v4.2",
        severity="P1-CRITICAL",
        service="fraud-scorer",
        environment="prod-us-east-1",
        recent_deploy="ml-inference-gpu v4.2.0 (ONNX Runtime 1.19 upgrade) deployed 14m ago",
        error_logs=(
            "2026-12-17T11:19:44Z ERROR fraud-scorer grpc._channel._InactiveRpcError: "
            "StatusCode.DEADLINE_EXCEEDED (deadline=250ms, actual=1890ms)\n"
            "ml-inference-gpu host=c7g.4xlarge CPU_wait_queue=94% context_switches=680k/sec\n"
            "ONNXRuntime WARN: OMP_NUM_THREADS not set; spawning 16 threads per worker (64 threads competing)"
        ),
    ),
]


LIVE_DEMO_POSTMORTEM_TEMPLATE = PostMortemInput(
    incident_id="INC-1205",
    title="Fraud Scorer gRPC DEADLINE_EXCEEDED on Model v4.2 (ONNX Thread Contention)",
    service="fraud-scorer",
    severity="P1-CRITICAL",
    root_cause=(
        "ml-inference-gpu v4.2.0 upgraded ONNX Runtime without setting `OMP_NUM_THREADS`, "
        "causing 4 Gunicorn workers x 16 OpenMP threads (64 threads) to thrash 16 vCPUs on c7g.4xlarge "
        "and spike p99 inference latency from 45ms to 1890ms."
    ),
    resolution_steps=(
        "Set `OMP_NUM_THREADS=4` and `ORT_INTRA_OP_NUM_THREADS=4` in ml-inference-gpu deployment env; "
        "Pin inference micro-batch size to `MAX_BATCH_SIZE=16`; "
        "Verify fraud-scorer gRPC p99 drops below 65ms."
    ),
    runbook_id="RB-31 (ONNX Thread Pinning & Inference Contention Fix)",
    runbook_worked=True,
    what_made_it_worse=(
        "Scaling HPA above 8 replicas exhausted GPU/VRAM host memory and triggered OOMKill cascade across inference nodes."
    ),
    owner="Sonia Patel (@spatel-ml / Risk & ML Platform)",
    mttr_minutes=5,
)
