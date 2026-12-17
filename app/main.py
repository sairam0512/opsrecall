"""FastAPI application for OpsRecall — Incident Response Agent powered by Hindsight."""

from __future__ import annotations

from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.agent import IncidentResponseAgent
from app.config import settings
from app.llm_service import GroqLLMService
from app.memory_service import HINDSIGHT_SDK_AVAILABLE, HindsightMemoryService
from app.models import (
    AlertInput,
    ComparisonResponse,
    ConfigUpdate,
    FollowUpQuestion,
    FollowUpResponse,
    PostMortemInput,
    SeedRequest,
)
from app.seed_data import (
    LIVE_DEMO_POSTMORTEM_TEMPLATE,
    PHASE_1_POSTMORTEMS,
    PHASE_2_POSTMORTEMS,
    SAMPLE_ALERTS,
)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

memory_service = HindsightMemoryService(settings)
llm_service = GroqLLMService(settings)
agent = IncidentResponseAgent(memory=memory_service, llm=llm_service, cfg=settings)

app = FastAPI(
    title="OpsRecall — Incident Response Agent with Hindsight Memory",
    description=(
        "AI Incident Response Agent that remembers past production outages, root causes, "
        "winning runbooks, and anti-pattern traps using Vectorize Hindsight."
    ),
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/status")
def get_status() -> dict:
    return {
        "app": "OpsRecall",
        "hindsight_mode": settings.hindsight_mode,
        "hindsight_sdk_installed": HINDSIGHT_SDK_AVAILABLE,
        "hindsight_base_url": settings.hindsight_base_url,
        "hindsight_bank_id": settings.hindsight_bank_id,
        "hindsight_api_key_set": bool(settings.hindsight_api_key),
        "llm_mode": settings.llm_mode,
        "groq_model": settings.groq_model,
        "groq_api_key_set": bool(settings.groq_api_key),
        "memory_count": memory_service.count_memories(),
        "runbook_count": len(memory_service.get_runbook_stats()),
    }


@app.post("/api/config")
def update_config(update: ConfigUpdate) -> dict:
    if update.hindsight_api_key is not None:
        settings.hindsight_api_key = update.hindsight_api_key.strip()
    if update.hindsight_base_url is not None and update.hindsight_base_url.strip():
        settings.hindsight_base_url = update.hindsight_base_url.strip()
    if update.hindsight_bank_id is not None and update.hindsight_bank_id.strip():
        settings.hindsight_bank_id = update.hindsight_bank_id.strip()
    if update.groq_api_key is not None:
        settings.groq_api_key = update.groq_api_key.strip()
    if update.groq_model is not None and update.groq_model.strip():
        settings.groq_model = update.groq_model.strip()
    return get_status()


@app.get("/api/alerts/samples")
def list_sample_alerts() -> dict:
    return {
        "alerts": [a.model_dump() for a in SAMPLE_ALERTS],
        "live_demo_postmortem": LIVE_DEMO_POSTMORTEM_TEMPLATE.model_dump(),
    }


@app.post("/api/triage/compare", response_model=ComparisonResponse)
def triage_compare(alert: AlertInput) -> ComparisonResponse:
    """Runs BOTH Stateless LLM and Hindsight-powered OpsRecall side-by-side."""
    return agent.triage_compare(alert)


@app.post("/api/followup", response_model=FollowUpResponse)
def ask_followup(req: FollowUpQuestion) -> FollowUpResponse:
    return agent.ask_followup(req)


@app.post("/api/memory/retain")
def retain_postmortem(pm: PostMortemInput) -> dict:
    """Retains a new post-mortem or war-room resolution lesson into Hindsight."""
    result = agent.learn_from_postmortem(pm)
    return {
        "status": "retained",
        "memory_count": memory_service.count_memories(),
        **result,
    }


@app.post("/api/memory/seed")
def seed_memories(req: SeedRequest) -> dict:
    """Seeds realistic historical post-mortems in phases to demonstrate the learning curve."""
    if req.phase == "phase1":
        items = PHASE_1_POSTMORTEMS
    elif req.phase == "phase2":
        items = PHASE_2_POSTMORTEMS
    else:
        items = PHASE_1_POSTMORTEMS + PHASE_2_POSTMORTEMS

    retained = []
    for pm in items:
        res = agent.learn_from_postmortem(pm)
        retained.append(
            {
                "incident_id": pm.incident_id,
                "service": pm.service,
                "mode": res["mode"],
            }
        )

    return {
        "status": "seeded",
        "phase": req.phase,
        "ingested_count": len(retained),
        "memory_count": memory_service.count_memories(),
        "items": retained,
    }


@app.delete("/api/memory/reset")
def reset_local_bank() -> dict:
    """Resets local memory mirror so you can re-demo Day-1 (0 memories) vs Month-3."""
    removed = memory_service.clear_local_bank()
    return {
        "status": "cleared",
        "removed_count": removed,
        "memory_count": memory_service.count_memories(),
        "note": (
            "Cleared local mirror. If connected to Hindsight Cloud, switch Bank ID in Settings "
            "(e.g. opsrecall-day1) to demo a fresh empty cloud bank."
        ),
    }


@app.get("/api/memory/list")
def list_memories() -> dict:
    return {
        "bank_id": settings.hindsight_bank_id,
        "count": memory_service.count_memories(),
        "memories": memory_service.list_memories(),
    }


@app.get("/api/memory/telemetry")
def get_telemetry() -> dict:
    return {
        "bank_id": settings.hindsight_bank_id,
        "events": [e.model_dump() for e in memory_service.telemetry],
    }


@app.get("/api/runbooks/stats")
def get_runbook_stats() -> dict:
    return {
        "runbooks": memory_service.get_runbook_stats(),
    }


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
