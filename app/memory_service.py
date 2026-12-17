"""Hindsight Memory Layer for OpsRecall.

Integrates directly with Vectorize's Hindsight SDK (`hindsight-client`) using the
three core memory primitives:
  - `retain()`  -> ingest post-mortems, Slack war-room logs, and resolution outcomes
  - `recall()`  -> retrieve relevant past incidents, root causes, and traps via TEMPR
  - `reflect()` -> synthesize cross-incident patterns and runbook reliability

When Hindsight Cloud or a self-hosted Hindsight server is not yet configured,
OpsRecall transparently falls back to a local persistent mirror store so the full
UI and before/after learning curve can be tested immediately.
"""

from __future__ import annotations

import inspect
import json
import math
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from app.config import Settings, settings as default_settings
from app.models import RecalledMemory, TelemetryEvent

try:
    from hindsight_client import Hindsight  # type: ignore

    HINDSIGHT_SDK_AVAILABLE = True
except ImportError:
    Hindsight = None  # type: ignore
    HINDSIGHT_SDK_AVAILABLE = False


STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "were", "have", "has",
    "been", "into", "after", "when", "then", "than", "over", "under", "about",
    "error", "alert", "issue", "prod", "production", "service", "incident",
    "failed", "failure", "high", "critical", "medium", "what", "which", "how",
}


def _tokenize(text: str) -> list[str]:
    tokens = re.findall(r"[a-zA-Z0-9][a-zA-Z0-9_\-:.]{1,}", text.lower())
    return [t for t in tokens if t not in STOPWORDS]


def _extract_incident_ref(text: str) -> Optional[str]:
    match = re.search(r"\b(INC-\d+|RB-\d+)\b", text)
    return match.group(1) if match else None


class HindsightMemoryService:
    """Manages Hindsight retain/recall/reflect calls and live memory telemetry."""

    def __init__(self, cfg: Settings = default_settings) -> None:
        self.cfg = cfg
        self._client: Any = None
        self._client_signature: Optional[tuple[str, str]] = None
        self.telemetry: list[TelemetryEvent] = []
        self._local_memories: list[dict[str, Any]] = []
        self._load_local_store()

    # ------------------------------------------------------------------
    # Client lifecycle & persistence
    # ------------------------------------------------------------------
    def _new_hindsight_client(self) -> Optional[Any]:
        """Creates a fresh thread-safe Hindsight SDK client for each request.

        Avoids cross-event-loop `aiohttp` ClientSession errors when FastAPI runs
        sync endpoints across different AnyIO worker threads.
        """
        if not HINDSIGHT_SDK_AVAILABLE:
            return None
        if self.cfg.hindsight_mode == "local_fallback":
            return None

        kwargs: dict[str, Any] = {"base_url": self.cfg.hindsight_base_url}
        if self.cfg.hindsight_api_key:
            kwargs["api_key"] = self.cfg.hindsight_api_key

        try:
            return Hindsight(**kwargs)
        except Exception:
            return None

    @staticmethod
    def _close_client(client: Any) -> None:
        if client is None:
            return
        try:
            if hasattr(client, "close"):
                client.close()
        except Exception:
            pass

    def _load_local_store(self) -> None:
        path = self.cfg.local_store_path
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    self._local_memories = data
            except Exception:
                self._local_memories = []

    def _save_local_store(self) -> None:
        try:
            self.cfg.local_store_path.write_text(
                json.dumps(self._local_memories, indent=2), encoding="utf-8"
            )
        except Exception:
            pass

    def _record_telemetry(
        self,
        operation: str,
        mode: str,
        latency_ms: float,
        summary: str,
        results_count: Optional[int] = None,
    ) -> TelemetryEvent:
        evt = TelemetryEvent(
            event_id=f"hs-{uuid.uuid4().hex[:8]}",
            operation=operation,  # type: ignore[arg-type]
            bank_id=self.cfg.hindsight_bank_id,
            mode=mode,
            latency_ms=round(latency_ms, 1),
            summary=summary,
            results_count=results_count,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )
        self.telemetry.insert(0, evt)
        self.telemetry = self.telemetry[:50]
        return evt

    @staticmethod
    def _call_with_supported_kwargs(fn: Any, **kwargs: Any) -> Any:
        """Calls a Hindsight SDK method passing only kwargs accepted by its installed version."""
        try:
            sig = inspect.signature(fn)
            has_var_kw = any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            )
            if has_var_kw:
                filtered = {k: v for k, v in kwargs.items() if v is not None}
            else:
                filtered = {
                    k: v
                    for k, v in kwargs.items()
                    if k in sig.parameters and v is not None
                }
            return fn(**filtered)
        except (TypeError, ValueError):
            # Fallback to minimal required positional/keyword arguments
            minimal = {k: v for k, v in kwargs.items() if k in ("bank_id", "content", "query") and v is not None}
            return fn(**minimal)

    # ------------------------------------------------------------------
    # Core Hindsight API: RETAIN
    # ------------------------------------------------------------------
    def retain(
        self,
        content: str,
        context: str = "incident_postmortem",
        timestamp: Optional[str] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Store an operational incident/post-mortem into Hindsight memory."""
        ts = timestamp or datetime.now(timezone.utc).isoformat()
        meta = metadata or {}
        mem_id = meta.get("incident_id") or f"mem-{uuid.uuid4().hex[:8]}"
        start = time.perf_counter()

        # Deduplicate in local mirror by incident_id or identical content
        existing_idx = next(
            (
                i
                for i, m in enumerate(self._local_memories)
                if m.get("bank_id") == self.cfg.hindsight_bank_id
                and (
                    (meta.get("incident_id") and m.get("metadata", {}).get("incident_id") == meta.get("incident_id"))
                    or m.get("content") == content
                )
            ),
            None,
        )

        record = {
            "memory_id": mem_id,
            "bank_id": self.cfg.hindsight_bank_id,
            "content": content,
            "context": context,
            "timestamp": ts,
            "metadata": meta,
        }

        mode_used = "local_fallback"
        remote_error: Optional[str] = None
        client = self._new_hindsight_client()

        if client is not None:
            try:
                tags = [str(meta["service"])] if meta.get("service") else None
                str_meta = {str(k): str(v) for k, v in meta.items() if v is not None} or None
                self._call_with_supported_kwargs(
                    client.retain,
                    bank_id=self.cfg.hindsight_bank_id,
                    content=content,
                    context=context,
                    timestamp=ts,
                    document_id=mem_id,
                    metadata=str_meta,
                    tags=tags,
                )
                mode_used = self.cfg.hindsight_mode
            except Exception as exc:
                remote_error = str(exc)
                mode_used = "local_fallback"
            finally:
                self._close_client(client)

        if existing_idx is not None:
            self._local_memories[existing_idx] = record
        else:
            self._local_memories.append(record)
        self._save_local_store()

        elapsed_ms = (time.perf_counter() - start) * 1000
        preview = content.splitlines()[0][:110]
        summary = f"Retained [{context}] {preview}"
        if remote_error:
            summary += f" (remote fallback: {remote_error[:60]})"

        evt = self._record_telemetry("retain", mode_used, elapsed_ms, summary, results_count=1)
        return {
            "memory_id": mem_id,
            "mode": mode_used,
            "remote_error": remote_error,
            "telemetry": evt.model_dump(),
        }

    # ------------------------------------------------------------------
    # Core Hindsight API: RECALL
    # ------------------------------------------------------------------
    def recall(
        self,
        query: str,
        budget: str = "mid",
        limit: int = 5,
    ) -> tuple[list[RecalledMemory], str]:
        """Recall relevant historical incidents, anti-patterns, and runbooks."""
        start = time.perf_counter()
        client = self._new_hindsight_client()
        mode_used = "local_fallback"
        recalled: list[RecalledMemory] = []

        if client is not None:
            try:
                resp = self._call_with_supported_kwargs(
                    client.recall,
                    bank_id=self.cfg.hindsight_bank_id,
                    query=query,
                    budget=budget,
                )
                raw_items = getattr(resp, "results", None)
                if raw_items is None and isinstance(resp, dict):
                    raw_items = resp.get("results", [])
                if raw_items:
                    for idx, item in enumerate(raw_items[:limit]):
                        text = (
                            getattr(item, "text", None)
                            or (item.get("text") if isinstance(item, dict) else None)
                            or str(item)
                        )
                        ctx = getattr(item, "context", None) or (
                            item.get("context") if isinstance(item, dict) else None
                        )
                        ts = getattr(item, "occurred_start", None) or getattr(
                            item, "timestamp", None
                        )
                        mtype = getattr(item, "type", None) or (
                            item.get("type") if isinstance(item, dict) else "experience"
                        )
                        score = getattr(item, "score", None) or (
                            item.get("score") if isinstance(item, dict) else round(max(0.55, 0.96 - idx * 0.08), 2)
                        )
                        recalled.append(
                            RecalledMemory(
                                memory_id=str(getattr(item, "id", f"hs-{idx+1}")),
                                incident_ref=_extract_incident_ref(text),
                                text=text,
                                context=ctx,
                                timestamp=str(ts) if ts else None,
                                relevance_score=round(float(score), 2),
                                memory_type=str(mtype),
                            )
                        )
                mode_used = self.cfg.hindsight_mode
            except Exception:
                mode_used = "local_fallback"
            finally:
                self._close_client(client)

        if mode_used == "local_fallback":
            recalled = self._local_recall(query=query, limit=limit)

        elapsed_ms = (time.perf_counter() - start) * 1000
        self._record_telemetry(
            "recall",
            mode_used,
            elapsed_ms,
            f"Recalled {len(recalled)} memories (budget={budget}) for: {query[:85]}",
            results_count=len(recalled),
        )
        return recalled, mode_used

    def _local_recall(self, query: str, limit: int = 5) -> list[RecalledMemory]:
        """Weighted multi-signal retrieval mirroring Hindsight TEMPR (lexical + entity + service)."""
        bank_memories = [
            m for m in self._local_memories if m.get("bank_id") == self.cfg.hindsight_bank_id
        ]
        if not bank_memories:
            return []

        query_tokens = set(_tokenize(query))
        if not query_tokens:
            return []

        # Compute IDF across bank
        doc_freq: dict[str, int] = {}
        tokenized_docs: list[set[str]] = []
        for mem in bank_memories:
            meta_str = " ".join(str(v) for v in mem.get("metadata", {}).values() if v)
            toks = set(_tokenize(mem["content"] + " " + meta_str))
            tokenized_docs.append(toks)
            for t in toks:
                doc_freq[t] = doc_freq.get(t, 0) + 1

        total_docs = len(bank_memories)
        scored: list[tuple[float, dict[str, Any]]] = []
        q_lower = query.lower()

        for mem, doc_toks in zip(bank_memories, tokenized_docs):
            overlap = query_tokens.intersection(doc_toks)
            if not overlap:
                continue

            # IDF-weighted overlap score
            idf_sum = sum(
                math.log((total_docs + 1) / (doc_freq.get(t, 1) + 0.5)) + 1.0
                for t in overlap
            )
            score = idf_sum / (math.sqrt(len(query_tokens)) + 1.5)

            # Strong entity/service match boost (like Hindsight entity graph traversal)
            meta = mem.get("metadata", {})
            service = str(meta.get("service", "")).lower()
            if service and service in q_lower:
                score += 2.2

            # Exact error signature / code phrase boost (avoid generic service names here)
            for key_phrase in (
                "pgbouncer", "max_client_conn", "503", "maxmemory", "oom", "redis",
                "commitfailedexception", "rebalance", "kafka", "envoy", "keepalive",
                "502", "deadline_exceeded", "onnx", "omp_num_threads", "ml-inference",
                "stripe", "tls", "jwks",
            ):
                if key_phrase in q_lower and key_phrase in mem["content"].lower():
                    score += 1.4

            scored.append((score, mem))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        if not scored:
            return []

        max_score = max(scored[0][0], 1.0)
        results: list[RecalledMemory] = []
        for raw_score, mem in scored[:limit]:
            # Filter out very weak incidental hits
            norm = min(0.99, round(raw_score / (max_score + 0.35), 2))
            if raw_score < 1.6:
                continue
            meta = mem.get("metadata", {})
            results.append(
                RecalledMemory(
                    memory_id=mem["memory_id"],
                    incident_ref=meta.get("incident_id") or _extract_incident_ref(mem["content"]),
                    text=mem["content"],
                    context=mem.get("context"),
                    timestamp=mem.get("timestamp"),
                    relevance_score=norm,
                    memory_type="postmortem" if "postmortem" in str(mem.get("context", "")) else "experience",
                )
            )
        return results

    # ------------------------------------------------------------------
    # Core Hindsight API: REFLECT
    # ------------------------------------------------------------------
    def reflect(
        self,
        query: str,
        recalled_memories: Optional[list[RecalledMemory]] = None,
        budget: str = "mid",
    ) -> tuple[str, str]:
        """Ask Hindsight to synthesize cross-incident insights and runbook guidance."""
        start = time.perf_counter()
        client = self._new_hindsight_client()
        mode_used = "local_fallback"
        reflection_text = ""

        if client is not None:
            try:
                resp = self._call_with_supported_kwargs(
                    client.reflect,
                    bank_id=self.cfg.hindsight_bank_id,
                    query=query,
                    budget=budget,
                )
                reflection_text = (
                    getattr(resp, "text", None)
                    or (resp.get("text") if isinstance(resp, dict) else None)
                    or str(resp)
                ).strip()
                if reflection_text:
                    mode_used = self.cfg.hindsight_mode
            except Exception:
                mode_used = "local_fallback"
            finally:
                self._close_client(client)

        if mode_used == "local_fallback":
            mems = recalled_memories if recalled_memories is not None else self._local_recall(query, limit=4)
            if not mems:
                reflection_text = (
                    "No prior incident memories match this failure pattern in the current Hindsight bank. "
                    "Treat this as a novel outage and retain the post-mortem once resolved so future alerts benefit."
                )
            else:
                refs = [m.incident_ref for m in mems if m.incident_ref]
                ref_str = ", ".join(dict.fromkeys(refs)) if refs else f"{len(mems)} historical entries"
                lines = [
                    f"Hindsight synthesis across {len(mems)} matched incident memories ({ref_str}):"
                ]
                for m in mems[:3]:
                    first_line = m.text.splitlines()[0].strip()
                    lines.append(f"- [{m.timestamp[:10] if m.timestamp else 'historical'}] {first_line}")
                reflection_text = "\n".join(lines)

        elapsed_ms = (time.perf_counter() - start) * 1000
        self._record_telemetry(
            "reflect",
            mode_used,
            elapsed_ms,
            f"Synthesized cross-incident reflection (budget={budget})",
            results_count=len(recalled_memories or []),
        )
        return reflection_text, mode_used

    # ------------------------------------------------------------------
    # Bank inspection & runbook analytics
    # ------------------------------------------------------------------
    def list_memories(self) -> list[dict[str, Any]]:
        mems = [
            m for m in self._local_memories if m.get("bank_id") == self.cfg.hindsight_bank_id
        ]
        mems.sort(key=lambda m: m.get("timestamp", ""), reverse=True)
        return mems

    def count_memories(self) -> int:
        return sum(
            1 for m in self._local_memories if m.get("bank_id") == self.cfg.hindsight_bank_id
        )

    def clear_local_bank(self) -> int:
        """Clears local memory mirror for the active bank (useful for resetting Day-1 demo)."""
        before = self.count_memories()
        self._local_memories = [
            m for m in self._local_memories if m.get("bank_id") != self.cfg.hindsight_bank_id
        ]
        self._save_local_store()
        return before

    def get_runbook_stats(self) -> list[dict[str, Any]]:
        """Aggregates learned runbook success/failure rates across retained incidents."""
        stats: dict[str, dict[str, Any]] = {}
        for mem in self.list_memories():
            meta = mem.get("metadata", {})
            rb = meta.get("runbook_id")
            if not rb:
                continue
            entry = stats.setdefault(
                rb,
                {
                    "runbook_id": rb,
                    "service": meta.get("service", "core"),
                    "worked_count": 0,
                    "failed_count": 0,
                    "incidents": [],
                    "avg_mttr_minutes": [],
                    "last_used": mem.get("timestamp"),
                },
            )
            if meta.get("runbook_worked", True):
                entry["worked_count"] += 1
            else:
                entry["failed_count"] += 1
            if meta.get("incident_id"):
                entry["incidents"].append(meta["incident_id"])
            if meta.get("mttr_minutes"):
                entry["avg_mttr_minutes"].append(meta["mttr_minutes"])

        result = []
        for entry in stats.values():
            total = entry["worked_count"] + entry["failed_count"]
            mttrs = entry["avg_mttr_minutes"]
            result.append(
                {
                    "runbook_id": entry["runbook_id"],
                    "service": entry["service"],
                    "worked_count": entry["worked_count"],
                    "failed_count": entry["failed_count"],
                    "success_rate": round((entry["worked_count"] / total) * 100) if total else 0,
                    "incidents": entry["incidents"],
                    "avg_mttr_minutes": round(sum(mttrs) / len(mttrs)) if mttrs else None,
                    "last_used": entry["last_used"],
                }
            )
        result.sort(key=lambda r: (r["success_rate"], r["worked_count"]), reverse=True)
        return result
