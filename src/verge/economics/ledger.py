"""Economics: the cost ledger behind 'total cost per verified task'.

Every pipeline phase records its cost against a task id. The primary
objective metric — cost per successfully completed, independently verified
task — counts ALL components (classify, llm, compile, verify, lookup,
execute, ops) for tasks whose execution ended ``status="ok"``.
"""

from __future__ import annotations


class CostLedger:
    """Append-only per-task, per-component cost accounting."""

    def __init__(self) -> None:
        self._events: list[dict] = []

    def record(
        self,
        task_id: str,
        component: str,
        *,
        duration_ms: float = 0.0,
        llm_calls: int = 0,
        llm_tokens_in: int = 0,
        llm_tokens_out: int = 0,
        status: str | None = None,
    ) -> None:
        event = {
            "task_id": task_id,
            "component": component,
            "duration_ms": float(duration_ms),
            "llm_calls": int(llm_calls),
            "llm_tokens_in": int(llm_tokens_in),
            "llm_tokens_out": int(llm_tokens_out),
        }
        if status is not None:
            event["status"] = status
        self._events.append(event)

    def snapshot(self) -> list[dict]:
        return [dict(e) for e in self._events]

    def _aggregate(self, events: list[dict]) -> dict:
        return {
            "duration_ms": sum(e["duration_ms"] for e in events),
            "llm_calls": sum(e["llm_calls"] for e in events),
            "llm_tokens_in": sum(e["llm_tokens_in"] for e in events),
            "llm_tokens_out": sum(e["llm_tokens_out"] for e in events),
            "events": len(events),
        }

    def totals(self, task_id: str | None = None) -> dict:
        events = [e for e in self._events if task_id is None or e["task_id"] == task_id]
        return self._aggregate(events)

    def totals_by_component(self, task_id: str | None = None) -> dict[str, dict]:
        by: dict[str, list[dict]] = {}
        for e in self._events:
            if task_id is not None and e["task_id"] != task_id:
                continue
            by.setdefault(e["component"], []).append(e)
        return {comp: self._aggregate(events) for comp, events in by.items()}

    def cost_per_verified_task(self) -> dict:
        verified = {
            e["task_id"]
            for e in self._events
            if e["component"] == "execute" and e.get("status") == "ok"
        }
        total_ms = sum(
            e["duration_ms"] for e in self._events if e["task_id"] in verified
        )
        n = len(verified)
        return {
            "verified_tasks": n,
            "total_cost_ms": total_ms,
            "cost_ms_per_verified_task": (total_ms / n) if n else 0.0,
        }
