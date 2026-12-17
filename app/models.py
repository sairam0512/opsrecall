"""Pydantic schemas for OpsRecall alerts, diagnoses, post-mortems, and Hindsight telemetry."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


Severity = Literal["P1-CRITICAL", "P2-HIGH", "P3-MEDIUM"]


class AlertInput(BaseModel):
    alert_id: str = Field(..., examples=["ALT-901"])
    title: str = Field(..., examples=["Checkout API 503 Storm & PgBouncer Pool Exhausted"])
    severity: Severity = "P1-CRITICAL"
    service: str = Field(..., examples=["checkout-service"])
    environment: str = "prod-us-east-1"
    error_logs: str = Field(..., description="Raw stack trace, metrics, or alert payload")
    recent_deploy: Optional[str] = Field(
        default=None, description="Recent deployment or config change near alert time"
    )
    budget: Literal["low", "mid", "high"] = "mid"


class RecalledMemory(BaseModel):
    memory_id: str
    incident_ref: Optional[str] = None
    text: str
    context: Optional[str] = None
    timestamp: Optional[str] = None
    relevance_score: float = 0.0
    memory_type: str = "experience"


class TelemetryEvent(BaseModel):
    event_id: str
    operation: Literal["retain", "recall", "reflect"]
    bank_id: str
    mode: str
    latency_ms: float
    summary: str
    results_count: Optional[int] = None
    timestamp: str


class DiagnosisResult(BaseModel):
    mode: Literal["stateless", "hindsight_memory"]
    probable_root_cause: str
    confidence: int = Field(ge=0, le=100)
    estimated_mttr_minutes: int
    recommended_runbook: Optional[str] = None
    action_steps: list[str]
    do_not_do_warnings: list[str]
    related_incidents: list[str]
    owner_to_page: Optional[str] = None
    memory_influence_summary: str
    llm_model: str
    latency_ms: float


class ComparisonResponse(BaseModel):
    alert: AlertInput
    stateless: DiagnosisResult
    with_memory: DiagnosisResult
    recalled_memories: list[RecalledMemory]
    reflection_summary: str
    memory_bank_size: int
    hindsight_mode: str
    llm_mode: str


class PostMortemInput(BaseModel):
    incident_id: str = Field(..., examples=["INC-1205"])
    title: str = Field(..., examples=["Fraud Scorer gRPC DEADLINE_EXCEEDED on Model v4.2"])
    service: str = Field(..., examples=["fraud-scorer"])
    severity: Severity = "P1-CRITICAL"
    root_cause: str
    resolution_steps: str
    runbook_id: Optional[str] = None
    runbook_worked: bool = True
    what_made_it_worse: Optional[str] = Field(
        default=None, description="Anti-patterns or failed fixes to warn future on-call engineers about"
    )
    owner: Optional[str] = None
    mttr_minutes: Optional[int] = None
    timestamp: Optional[str] = None


class SeedRequest(BaseModel):
    phase: Literal["phase1", "phase2", "all"] = "all"


class FollowUpQuestion(BaseModel):
    alert_id: str
    service: str
    question: str
    use_memory: bool = True


class FollowUpResponse(BaseModel):
    answer: str
    recalled_memories: list[RecalledMemory]
    reflection: Optional[str] = None
    hindsight_mode: str
    llm_mode: str


class ConfigUpdate(BaseModel):
    hindsight_api_key: Optional[str] = None
    hindsight_base_url: Optional[str] = None
    hindsight_bank_id: Optional[str] = None
    groq_api_key: Optional[str] = None
    groq_model: Optional[str] = None
