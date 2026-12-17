"""Core Incident Response Agent orchestrating Hindsight memory + Groq LLM."""

from __future__ import annotations

from datetime import datetime, timezone

from app.config import Settings, settings as default_settings
from app.llm_service import GroqLLMService
from app.memory_service import HindsightMemoryService
from app.models import (
    AlertInput,
    ComparisonResponse,
    FollowUpQuestion,
    FollowUpResponse,
    PostMortemInput,
)


def format_postmortem_memory(pm: PostMortemInput) -> str:
    """Formats a structured post-mortem into a high-signal memory entry for Hindsight."""
    lines = [
        f"{pm.incident_id} [{pm.severity}] {pm.title} (Service: {pm.service})",
        f"Root Cause: {pm.root_cause}",
        f"Resolution Steps: {pm.resolution_steps}",
    ]
    if pm.runbook_id:
        outcome = "WORKED" if pm.runbook_worked else "FAILED"
        lines.append(f"Runbook: {pm.runbook_id} (Outcome: {outcome})")
    if pm.what_made_it_worse:
        lines.append(f"DO NOT / What Made It Worse: {pm.what_made_it_worse}")
    if pm.owner:
        lines.append(f"Owner: {pm.owner}")
    if pm.mttr_minutes is not None:
        lines.append(f"MTTR: {pm.mttr_minutes} min")
    return "\n".join(lines)


class IncidentResponseAgent:
    """OpsRecall Agent: compares stateless triage vs. Hindsight-augmented triage and learns from post-mortems."""

    def __init__(
        self,
        memory: HindsightMemoryService,
        llm: GroqLLMService,
        cfg: Settings = default_settings,
    ) -> None:
        self.memory = memory
        self.llm = llm
        self.cfg = cfg

    def triage_compare(self, alert: AlertInput) -> ComparisonResponse:
        """Runs BOTH a stateless diagnosis and a Hindsight-powered diagnosis side-by-side."""
        # 1. Stateless baseline (NO Hindsight memory)
        stateless_diag = self.llm.diagnose(
            alert=alert,
            mode="stateless",
            recalled_memories=[],
            reflection_summary="",
        )

        # 2. Hindsight RECALL — fetch relevant past incidents, root causes, anti-patterns, runbooks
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

        # 3. Hindsight REFLECT — synthesize cross-incident patterns & warnings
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

        # 4. Hindsight-grounded diagnosis
        memory_diag = self.llm.diagnose(
            alert=alert,
            mode="hindsight_memory",
            recalled_memories=recalled_memories,
            reflection_summary=reflection_summary,
        )

        return ComparisonResponse(
            alert=alert,
            stateless=stateless_diag,
            with_memory=memory_diag,
            recalled_memories=recalled_memories,
            reflection_summary=reflection_summary,
            memory_bank_size=self.memory.count_memories(),
            hindsight_mode=hindsight_mode,
            llm_mode=self.cfg.llm_mode,
        )

    def learn_from_postmortem(self, pm: PostMortemInput) -> dict:
        """Retains a new incident post-mortem or war-room resolution lesson into Hindsight."""
        content = format_postmortem_memory(pm)
        ts = pm.timestamp or datetime.now(timezone.utc).isoformat()
        metadata = {
            "incident_id": pm.incident_id,
            "title": pm.title,
            "service": pm.service,
            "severity": pm.severity,
            "runbook_id": pm.runbook_id,
            "runbook_worked": pm.runbook_worked,
            "owner": pm.owner,
            "mttr_minutes": pm.mttr_minutes,
        }
        return self.memory.retain(
            content=content,
            context=f"postmortem:{pm.service}",
            timestamp=ts,
            metadata=metadata,
        )

    def ask_followup(self, req: FollowUpQuestion) -> FollowUpResponse:
        """Interactive on-call follow-up Q&A grounded in Hindsight recall & reflect."""
        recalled = []
        reflection = None
        hs_mode = self.cfg.hindsight_mode

        if req.use_memory:
            recalled, hs_mode = self.memory.recall(
                query=f"{req.service} {req.alert_id}: {req.question}",
                budget="mid",
                limit=4,
            )
            reflection, _ = self.memory.reflect(
                query=f"For {req.service}, answer: {req.question}",
                recalled_memories=recalled,
                budget="low",
            )

        answer = self.llm.answer_followup(
            alert_id=req.alert_id,
            service=req.service,
            question=req.question,
            recalled_memories=recalled,
            reflection=reflection,
            use_memory=req.use_memory,
        )
        return FollowUpResponse(
            answer=answer,
            recalled_memories=recalled,
            reflection=reflection,
            hindsight_mode=hs_mode,
            llm_mode=self.cfg.llm_mode,
        )
