"""End-to-end tests for OpsRecall API, Hindsight learning loop, and runbook analytics."""

from pathlib import Path
from fastapi.testclient import TestClient

from app.main import app, memory_service
from app.seed_data import LIVE_DEMO_POSTMORTEM_TEMPLATE, SAMPLE_ALERTS


def setup_function():
    # Ensure clean isolated local bank before each test
    memory_service.cfg.hindsight_api_key = ""
    memory_service.cfg.hindsight_base_url = "https://api.hindsight.vectorize.io"
    memory_service.cfg.groq_api_key = ""
    memory_service.cfg.hindsight_bank_id = "test-opsrecall-bank"
    memory_service.cfg.local_store_path = Path(".opsrecall_test_memory.json")
    memory_service.clear_local_bank()
    memory_service.telemetry.clear()


def teardown_function():
    p = Path(".opsrecall_test_memory.json")
    if p.exists():
        p.unlink()


client = TestClient(app)


def test_day1_vs_month3_learning_curve():
    alt_901 = SAMPLE_ALERTS[0].model_dump()

    # Day 1: Empty bank -> 0 recalled memories, low confidence
    resp_day1 = client.post("/api/triage/compare", json=alt_901)
    assert resp_day1.status_code == 200
    data_day1 = resp_day1.json()
    assert data_day1["memory_bank_size"] == 0
    assert len(data_day1["recalled_memories"]) == 0
    assert data_day1["with_memory"]["recommended_runbook"] is None

    # Seed full incident history (10 post-mortems)
    seed_resp = client.post("/api/memory/seed", json={"phase": "all"})
    assert seed_resp.status_code == 200
    assert seed_resp.json()["memory_count"] == 10

    # Month 3: Same alert -> recalls INC-1042 / INC-1089, RB-07, and DO-NOT-DO warning
    resp_m3 = client.post("/api/triage/compare", json=alt_901)
    assert resp_m3.status_code == 200
    data_m3 = resp_m3.json()
    assert data_m3["memory_bank_size"] == 10
    assert len(data_m3["recalled_memories"]) >= 2
    assert data_m3["with_memory"]["confidence"] > data_m3["stateless"]["confidence"]
    assert data_m3["with_memory"]["estimated_mttr_minutes"] < data_m3["stateless"]["estimated_mttr_minutes"]
    assert "RB-07" in (data_m3["with_memory"]["recommended_runbook"] or "")
    assert len(data_m3["with_memory"]["do_not_do_warnings"]) >= 1
    assert "INC-1042" in data_m3["with_memory"]["related_incidents"]


def test_live_learning_loop_on_unseen_alert():
    # Seed baseline history (does NOT contain fraud-scorer Model v4.2 ONNX outage)
    client.post("/api/memory/seed", json={"phase": "all"})
    alt_905 = SAMPLE_ALERTS[4].model_dump()

    # Before teaching: no RB-31 known
    before = client.post("/api/triage/compare", json=alt_905).json()
    assert "RB-31" not in (before["with_memory"]["recommended_runbook"] or "")

    # Retain new post-mortem INC-1205 live
    retain_resp = client.post(
        "/api/memory/retain", json=LIVE_DEMO_POSTMORTEM_TEMPLATE.model_dump()
    )
    assert retain_resp.status_code == 200
    assert retain_resp.json()["memory_count"] == 11

    # Immediately re-triage ALT-905 -> recalls RB-31 and HPA warning!
    after = client.post("/api/triage/compare", json=alt_905).json()
    assert "RB-31" in (after["with_memory"]["recommended_runbook"] or "")
    assert "INC-1205" in after["with_memory"]["related_incidents"]
    assert any("HPA" in w or "GPU" in w for w in after["with_memory"]["do_not_do_warnings"])


def test_runbooks_telemetry_and_ui_served():
    client.post("/api/memory/seed", json={"phase": "all"})
    rb_resp = client.get("/api/runbooks/stats")
    assert rb_resp.status_code == 200
    runbooks = rb_resp.json()["runbooks"]
    assert len(runbooks) >= 5
    # RB-02 failed once -> 0% success rate
    rb02 = [r for r in runbooks if "RB-02" in r["runbook_id"]][0]
    assert rb02["success_rate"] == 0

    tele_resp = client.get("/api/memory/telemetry")
    assert tele_resp.status_code == 200
    assert len(tele_resp.json()["events"]) >= 10

    ui_resp = client.get("/")
    assert ui_resp.status_code == 200
    assert "OpsRecall" in ui_resp.text
