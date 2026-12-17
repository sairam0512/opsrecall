"""Groq LLM Service with resilient JSON/tool error handling and local fallback.

Supports Groq's recommended fast models (`qwen/qwen3-32b`, `openai/gpt-oss-120b`,
or any Groq-hosted model). Explicitly handles reasoning tags (`<think>...</think>`),
malformed JSON, and function-calling errors gracefully.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Optional

from app.config import Settings, settings as default_settings
from app.models import AlertInput, DiagnosisResult, RecalledMemory

try:
    from groq import Groq  # type: ignore

    GROQ_SDK_AVAILABLE = True
except ImportError:
    Groq = None  # type: ignore
    GROQ_SDK_AVAILABLE = False


DIAGNOSIS_SYSTEM_PROMPT = """You are an on-call Site Reliability Engineer (SRE) diagnosing a live production incident.
Respond ONLY with a single valid JSON object (no markdown fences, no commentary outside JSON) with these exact keys:
{
  "probable_root_cause": "concise specific root cause",
  "confidence": 0-100 integer,
  "estimated_mttr_minutes": positive integer,
  "recommended_runbook": "Runbook ID and short name or null",
  "action_steps": ["concrete step 1", "concrete step 2", "concrete step 3"],
  "do_not_do_warnings": ["specific dangerous action to avoid based on past outages"],
  "related_incidents": ["INC-XXXX"],
  "owner_to_page": "engineer or team name or null",
  "memory_influence_summary": "1 sentence explaining whether past operational memory informed this diagnosis"
}
If NO historical incident memory is provided, you MUST rely strictly on generic SRE best practices, set related_incidents to [], do_not_do_warnings to [], recommended_runbook to null, and keep confidence realistic (35-55).
If Hindsight historical memories ARE provided, ground EVERY recommendation, runbook ID, owner, and DO-NOT-DO warning specifically in those memories and cite exact incident IDs!"""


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


class GroqLLMService:
    """Runs stateless and memory-augmented incident diagnoses via Groq (or local fallback)."""

    def __init__(self, cfg: Settings = default_settings) -> None:
        self.cfg = cfg
        self._client: Any = None
        self._client_key: Optional[str] = None

    def _get_client(self) -> Optional[Any]:
        if not GROQ_SDK_AVAILABLE or not self.cfg.groq_api_key:
            return None
        if self._client is not None and self._client_key == self.cfg.groq_api_key:
            return self._client
        try:
            self._client = Groq(api_key=self.cfg.groq_api_key)
            self._client_key = self.cfg.groq_api_key
            return self._client
        except Exception:
            return None

    def diagnose(
        self,
        alert: AlertInput,
        mode: str,
        recalled_memories: list[RecalledMemory],
        reflection_summary: str,
    ) -> DiagnosisResult:
        """Generate either a stateless or Hindsight-powered structured diagnosis."""
        start = time.perf_counter()
        client = self._get_client()

        if client is not None:
            user_prompt = self._build_prompt(alert, mode, recalled_memories, reflection_summary)
            parsed = self._call_groq_json(client, user_prompt)
            if parsed is not None:
                elapsed_ms = (time.perf_counter() - start) * 1000
                return self._to_diagnosis(parsed, mode, self.cfg.groq_model, elapsed_ms)

        # Deterministic structured fallback when GROQ_API_KEY is unset or API fails
        result = self._fallback_diagnosis(alert, mode, recalled_memories, reflection_summary)
        result.latency_ms = round((time.perf_counter() - start) * 1000, 1)
        return result

    def answer_followup(
        self,
        alert_id: str,
        service: str,
        question: str,
        recalled_memories: list[RecalledMemory],
        reflection: Optional[str],
        use_memory: bool,
    ) -> str:
        client = self._get_client()
        mem_block = (
            "\n\n".join(
                f"[{m.incident_ref or m.memory_id} | {m.timestamp or 'historical'}]\n{m.text}"
                for m in recalled_memories
            )
            if (use_memory and recalled_memories)
            else "No historical incident memory available."
        )

        if client is not None:
            prompt = (
                f"Alert: {alert_id} (service: {service})\n"
                f"On-call Engineer Question: {question}\n\n"
                f"Hindsight Recalled Memories:\n{mem_block}\n\n"
                f"Hindsight Reflection:\n{reflection or 'None'}\n\n"
                "Answer concisely and actionably like a staff SRE. Cite exact INC-IDs, runbooks, and warnings when present."
            )
            try:
                completion = client.chat.completions.create(
                    model=self.cfg.groq_model,
                    messages=[
                        {
                            "role": "system",
                            "content": "You are OpsRecall, a senior SRE assistant grounded in Hindsight operational memory. Be concise, concrete, and cite exact incident IDs and runbooks.",
                        },
                        {"role": "user", "content": prompt},
                    ],
                    temperature=0.2,
                    max_tokens=1200,
                )
                raw = completion.choices[0].message.content or ""
                return re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
            except Exception:
                pass

        # Local fallback answer
        if not use_memory or not recalled_memories:
            return (
                f"[Stateless Mode — No Hindsight Memory] For `{service}` (`{alert_id}`): "
                "Check recent service logs, inspect container CPU/memory saturation, verify downstream dependencies, "
                "and consider rolling back the latest deployment if error rates keep climbing."
            )

        lines = [
            f"Based on {len(recalled_memories)} recalled Hindsight memories for `{service}`:"
        ]
        for mem in recalled_memories[:3]:
            ref = mem.incident_ref or mem.memory_id
            excerpt = " ".join(mem.text.splitlines()[:4])
            lines.append(f"- **{ref}** ({mem.timestamp[:10] if mem.timestamp else 'past'}): {excerpt}")
        if reflection:
            lines.append(f"\n**Hindsight Reflection:** {reflection}")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _build_prompt(
        self,
        alert: AlertInput,
        mode: str,
        recalled_memories: list[RecalledMemory],
        reflection_summary: str,
    ) -> str:
        base = (
            f"INCOMING PRODUCTION ALERT:\n"
            f"- Alert ID: {alert.alert_id}\n"
            f"- Title: {alert.title}\n"
            f"- Severity: {alert.severity}\n"
            f"- Service: {alert.service} ({alert.environment})\n"
            f"- Recent Deploy: {alert.recent_deploy or 'None reported'}\n"
            f"- Logs / Stack Trace:\n{alert.error_logs}\n"
        )
        if mode == "stateless" or not recalled_memories:
            return (
                base
                + "\nHISTORICAL MEMORY: None (Stateless mode — no prior incident history available)."
            )

        mem_text = "\n\n".join(
            f"--- Memory {idx+1} (ref={m.incident_ref or m.memory_id}, score={m.relevance_score}, date={m.timestamp or 'unknown'}) ---\n{m.text}"
            for idx, m in enumerate(recalled_memories)
        )
        return (
            base
            + f"\nHINDSIGHT RECALLED MEMORIES:\n{mem_text}\n\n"
            + f"HINDSIGHT REFLECTION SYNTHESIS:\n{reflection_summary}\n"
        )

    def _call_groq_json(self, client: Any, user_prompt: str) -> Optional[dict[str, Any]]:
        """Calls Groq with retry and graceful fallback if JSON/function calling fails."""
        attempts = [
            {"response_format": {"type": "json_object"}},
            {},  # Retry without strict json_object if model raises tool/format error
        ]
        for extra_kwargs in attempts:
            try:
                completion = client.chat.completions.create(
                    model=self.cfg.groq_model,
                    messages=[
                        {"role": "system", "content": DIAGNOSIS_SYSTEM_PROMPT},
                        {"role": "user", "content": user_prompt},
                    ],
                    temperature=0.15,
                    max_tokens=2048,
                    **extra_kwargs,
                )
                content = completion.choices[0].message.content or ""
                return _strip_think_and_extract_json(content)
            except Exception:
                continue
        return None

    @staticmethod
    def _to_diagnosis(
        data: dict[str, Any], mode: str, model_name: str, latency_ms: float
    ) -> DiagnosisResult:
        def _as_list(val: Any) -> list[str]:
            if isinstance(val, list):
                return [str(x) for x in val if x]
            if isinstance(val, str) and val.strip():
                return [val.strip()]
            return []

        conf = int(data.get("confidence", 50))
        conf = max(0, min(100, conf))
        mttr = int(data.get("estimated_mttr_minutes", 35))
        mttr = max(1, mttr)

        return DiagnosisResult(
            mode=mode,  # type: ignore[arg-type]
            probable_root_cause=str(data.get("probable_root_cause", "Unknown root cause")),
            confidence=conf,
            estimated_mttr_minutes=mttr,
            recommended_runbook=data.get("recommended_runbook"),
            action_steps=_as_list(data.get("action_steps"))[:6],
            do_not_do_warnings=_as_list(data.get("do_not_do_warnings"))[:5],
            related_incidents=_as_list(data.get("related_incidents"))[:5],
            owner_to_page=data.get("owner_to_page"),
            memory_influence_summary=str(
                data.get("memory_influence_summary", "Standard SRE triage.")
            ),
            llm_model=model_name,
            latency_ms=round(latency_ms, 1),
        )

    # ------------------------------------------------------------------
    # Structured Local Fallback (Demonstrates clear Stateless vs Memory diff)
    # ------------------------------------------------------------------
    def _fallback_diagnosis(
        self,
        alert: AlertInput,
        mode: str,
        recalled_memories: list[RecalledMemory],
        reflection_summary: str,
    ) -> DiagnosisResult:
        text_blob = f"{alert.title} {alert.service} {alert.error_logs}".lower()

        if mode == "stateless" or not recalled_memories:
            return self._generic_stateless_diagnosis(alert, text_blob, mode)

        # Memory-grounded structured extraction directly from recalled Hindsight memories
        combined = "\n".join(m.text for m in recalled_memories)
        incidents = list(dict.fromkeys(re.findall(r"\bINC-\d+\b", combined)))
        runbooks = list(dict.fromkeys(re.findall(r"\bRB-\d+(?:\s*\([^)]+\))?", combined)))

        root_causes = re.findall(r"Root Cause:\s*(.+)", combined)
        resolutions = re.findall(r"Resolution(?:\s*Steps)?:\s*(.+)", combined)
        warnings = re.findall(r"(?:DO NOT|What Made It Worse|Warning|Trap):\s*(.+)", combined, flags=re.IGNORECASE)
        owners = re.findall(r"Owner:\s*(.+)", combined)
        mttrs = [int(x) for x in re.findall(r"MTTR:\s*(\d+)\s*min", combined, flags=re.IGNORECASE)]

        action_steps: list[str] = []
        for res in resolutions[:3]:
            for part in re.split(r"\s*;\s*|\s*\|\s*", res):
                clean = part.strip()
                if clean and clean not in action_steps:
                    action_steps.append(clean)
        if not action_steps:
            action_steps = [
                f"Apply documented fix from {incidents[0] if incidents else 'recalled post-mortem'}.",
                f"Verify {alert.service} error rate drops below 0.5% over 5 minutes.",
            ]

        clean_warnings = list(dict.fromkeys(w.strip() for w in warnings if w.strip()))[:4]
        top_score = recalled_memories[0].relevance_score if recalled_memories else 0.7
        confidence = min(97, max(76, int(72 + top_score * 24 + len(recalled_memories) * 2)))
        est_mttr = min(mttrs) if mttrs else 6

        return DiagnosisResult(
            mode="hindsight_memory",
            probable_root_cause=(
                root_causes[0].strip()
                if root_causes
                else f"Matches historical failure pattern in {', '.join(incidents[:2]) or 'Hindsight memory bank'}."
            ),
            confidence=confidence,
            estimated_mttr_minutes=est_mttr,
            recommended_runbook=runbooks[0] if runbooks else None,
            action_steps=action_steps[:5],
            do_not_do_warnings=clean_warnings,
            related_incidents=incidents[:4],
            owner_to_page=owners[0].strip() if owners else None,
            memory_influence_summary=(
                f"Grounded in {len(recalled_memories)} Hindsight memories "
                f"({', '.join(incidents[:3]) if incidents else 'historical notes'}); "
                f"surfaced {len(clean_warnings)} anti-pattern warning(s) and proven runbook."
            ),
            llm_model=f"{self.cfg.groq_model} (local-sim)",
            latency_ms=0.0,
        )

    def _generic_stateless_diagnosis(
        self, alert: AlertInput, text_blob: str, mode: str
    ) -> DiagnosisResult:
        if "pgbouncer" in text_blob or "503" in text_blob or "connection" in text_blob:
            root = "Possible database connection saturation or upstream timeout on checkout/payment path."
            steps = [
                f"Restart `{alert.service}` pods to clear stuck connections.",
                "Inspect PostgreSQL CPU utilization and slow query logs.",
                "Increase connection pool size and check network latency.",
            ]
        elif "redis" in text_blob or "maxmemory" in text_blob or "oom" in text_blob:
            root = "Redis memory exhaustion causing write rejections and elevated auth latency."
            steps = [
                "Run `FLUSHDB` or evict keys to immediately free Redis RAM.",
                "Scale up the Redis instance memory tier.",
                "Inspect application caching patterns for large payloads.",
            ]
        elif "kafka" in text_blob or "rebalance" in text_blob or "lag" in text_blob:
            root = "Consumer group lag spike possibly caused by under-provisioned consumers or broker pressure."
            steps = [
                "Scale up consumer pod replicas immediately to drain backlog.",
                "Check Kafka broker disk I/O and partition leadership.",
                "Restart stuck consumer group instances.",
            ]
        elif "502" in text_blob or "envoy" in text_blob or "reset" in text_blob:
            root = "Upstream gateway 502 error likely caused by unhealthy backend targets or TLS mismatch."
            steps = [
                "Check upstream pod liveness/readiness probes.",
                "Verify TLS certificate validity on ingress controller.",
                "Restart ingress gateway pods and monitor 5xx rate.",
            ]
        else:
            root = f"Elevated error rate or latency anomaly in `{alert.service}` — root cause undetermined without historical context."
            steps = [
                f"Inspect recent logs and metrics for `{alert.service}`.",
                "Scale horizontally via HPA to absorb load spikes.",
                "Consider rolling back the latest deployment if errors persist.",
            ]

        note = (
            "Zero memory used — generic textbook SRE advice (no knowledge of past outages, failed fixes, or internal runbooks)."
            if mode == "stateless"
            else "Hindsight memory bank currently has no matching prior incidents for this failure pattern. Log a post-mortem after fixing so OpsRecall learns!"
        )
        return DiagnosisResult(
            mode=mode,  # type: ignore[arg-type]
            probable_root_cause=root,
            confidence=42,
            estimated_mttr_minutes=45,
            recommended_runbook=None,
            action_steps=steps,
            do_not_do_warnings=[],
            related_incidents=[],
            owner_to_page=None,
            memory_influence_summary=note,
            llm_model=f"{self.cfg.groq_model} (local-sim)",
            latency_ms=0.0,
        )
