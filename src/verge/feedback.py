"""Loop 5 feedback wiring: cross-component learning.

When VERGE executes a capability, the outcome flows to three consumers:
1. Cascade's memory (signal classification reinforced or weakened)
2. eval-cards' model qualification (proposer success rate updated)
3. VEF's value measurement (LLM calls avoided, cost savings)

This module is the collector that aggregates execution outcomes and
produces feedback events for Kafka publishing. In production, the
`drain()` method publishes to `tasks.completed` and `model.performance`
topics. In the prototype, it returns the events for inspection.

The collector also maintains aggregated statistics that answer:
- "Which signal types are performing well?" (cascade_feedback)
- "Which models produce the most reliable capabilities?" (model_feedback)
- "How much value has each tenant received?" (value_feedback)
"""

from __future__ import annotations

import time
from collections import defaultdict
from typing import Any


class FeedbackCollector:
    """Aggregates execution outcomes into cross-component feedback."""

    def __init__(self):
        self._events: list[dict] = []
        self._by_task_type: dict[str, list[dict]] = defaultdict(list)
        self._by_model: dict[str, list[dict]] = defaultdict(list)
        self._by_tenant: dict[str, list[dict]] = defaultdict(list)

    def record_execution(
        self,
        *,
        tenant: str,
        capability_id: str,
        task_type: str,
        status: str,
        llm_calls: int,
        duration_ms: float,
        proposer_model: str,
    ) -> None:
        event = {
            "event_type": "task.completed",
            "tenant": tenant,
            "capability_id": capability_id,
            "task_type": task_type,
            "status": status,
            "llm_calls": llm_calls,
            "duration_ms": duration_ms,
            "proposer_model": proposer_model,
            "timestamp": time.time(),
        }
        self._events.append(event)
        self._by_task_type[task_type].append(event)
        self._by_model[proposer_model].append(event)
        self._by_tenant[tenant].append(event)

    # --- Cascade feedback (Loop 5 → Loop 1) ---

    def cascade_feedback(self, task_type: str) -> dict:
        """Signal-type outcome statistics for Cascade's memory."""
        events = self._by_task_type.get(task_type, [])
        if not events:
            return {"total_executions": 0, "successful": 0, "success_rate": 0.0}
        successful = sum(1 for e in events if e["status"] == "ok")
        return {
            "task_type": task_type,
            "total_executions": len(events),
            "successful": successful,
            "success_rate": round(successful / len(events), 4),
        }

    # --- eval-cards feedback (Loop 5 → Loop 3) ---

    def model_feedback(self, model: str) -> dict:
        """Model reliability statistics for eval-cards qualification updates."""
        events = self._by_model.get(model, [])
        if not events:
            return {
                "model": model, "total_outcomes": 0,
                "capability_admission_rate": None,
            }
        successful = sum(1 for e in events if e["status"] == "ok")
        return {
            "model": model,
            "total_outcomes": len(events),
            "successful_outcomes": successful,
            "capability_admission_rate": round(successful / len(events), 4),
        }

    def model_ranking(self) -> list[dict]:
        """Models ranked by success rate (most reliable first)."""
        models = []
        for model in self._by_model:
            feedback = self.model_feedback(model)
            if feedback["total_outcomes"] > 0:
                models.append(feedback)
        models.sort(key=lambda m: -(m.get("capability_admission_rate") or 0))
        return models

    # --- VEF feedback (Loop 5 → value measurement) ---

    def value_feedback(self, tenant: str) -> dict:
        """Value statistics for VEF: how much was saved."""
        events = self._by_tenant.get(tenant, [])
        if not events:
            return {"llm_calls_avoided": 0, "total_executions": 0}
        total = len(events)
        llm_calls = sum(e["llm_calls"] for e in events)
        return {
            "tenant": tenant,
            "total_executions": total,
            "total_llm_calls": llm_calls,
            "llm_calls_avoided": total - llm_calls,
        }

    # --- Event management ---

    def pending_events(self) -> list[dict]:
        """Events waiting to be published to Kafka."""
        return list(self._events)

    def drain(self) -> list[dict]:
        """Remove and return all pending events (for Kafka publishing).

        Aggregated statistics survive the drain — only the raw event
        queue is cleared. This allows continuous aggregation without
        unbounded memory growth."""
        events = self._events
        self._events = []
        return events
