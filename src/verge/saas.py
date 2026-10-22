"""Multi-tenant SaaS layer: usage tracking, cost attribution, analytics.

Answers the questions every SaaS needs to answer:
- "How much has this tenant saved?" (LLM calls avoided)
- "Which capabilities are most valuable?" (execution frequency × value)
- "What's the cache hit rate?" (cached vs. LLM-invoked executions)
- "Which capabilities are failing?" (success rate per capability)

Design: in-memory tracker (prototype) with a clean interface for backing
with a database in production. The tracker is per-gateway-instance; for
multi-instance deployment, use Kafka's tasks.completed topic as the source
of truth and this tracker as a read cache.
"""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any


@dataclass
class UsageEvent:
    tenant: str
    capability_id: str
    status: str  # "ok" | "error" | "rejected"
    duration_ms: float
    llm_calls: int
    timestamp: float = field(default_factory=time.time)


class UsageTracker:
    """Per-tenant usage tracking and analytics."""

    def __init__(self):
        self._events: list[UsageEvent] = []

    def record(
        self,
        *,
        tenant: str,
        capability_id: str,
        status: str,
        duration_ms: float,
        llm_calls: int,
    ) -> None:
        self._events.append(UsageEvent(
            tenant=tenant, capability_id=capability_id,
            status=status, duration_ms=duration_ms, llm_calls=llm_calls,
        ))

    def _tenant_events(self, tenant: str) -> list[UsageEvent]:
        return [e for e in self._events if e.tenant == tenant]

    def tenant_summary(self, tenant: str) -> dict:
        events = self._tenant_events(tenant)
        if not events:
            return {
                "total_executions": 0, "total_llm_calls": 0,
                "cache_hit_rate": 0.0, "llm_calls_avoided": 0,
                "capabilities_used": 0, "avg_duration_ms": 0.0,
            }

        total = len(events)
        llm_calls = sum(e.llm_calls for e in events)
        ok_count = sum(1 for e in events if e.status == "ok")
        capabilities = {e.capability_id for e in events}
        avg_duration = sum(e.duration_ms for e in events) / total

        # Cache hit rate: executions that didn't invoke the LLM
        cached = sum(1 for e in events if e.llm_calls == 0)
        cache_hit_rate = cached / total if total else 0.0

        # LLM calls avoided: if every execution had required an LLM call,
        # we'd have `total` calls; we actually had `llm_calls`
        llm_calls_avoided = total - llm_calls

        return {
            "total_executions": total,
            "total_llm_calls": llm_calls,
            "successful_executions": ok_count,
            "cache_hit_rate": round(cache_hit_rate, 4),
            "llm_calls_avoided": llm_calls_avoided,
            "capabilities_used": len(capabilities),
            "avg_duration_ms": round(avg_duration, 2),
        }

    def capability_ranking(self, tenant: str) -> list[dict]:
        """Capabilities ranked by execution count (most used first)."""
        events = self._tenant_events(tenant)
        by_capability: dict[str, list[UsageEvent]] = defaultdict(list)
        for e in events:
            by_capability[e.capability_id].append(e)

        ranking = []
        for cap_id, cap_events in by_capability.items():
            total = len(cap_events)
            ok = sum(1 for e in cap_events if e.status == "ok")
            llm = sum(e.llm_calls for e in cap_events)
            avg_ms = sum(e.duration_ms for e in cap_events) / total
            ranking.append({
                "capability_id": cap_id,
                "executions": total,
                "successful": ok,
                "success_rate": round(ok / total, 4) if total else 0.0,
                "llm_calls": llm,
                "avg_duration_ms": round(avg_ms, 2),
            })

        ranking.sort(key=lambda x: -x["executions"])
        return ranking

    def dashboard_data(self, tenant: str) -> dict:
        """Complete dashboard payload for a tenant."""
        summary = self.tenant_summary(tenant)
        capabilities = self.capability_ranking(tenant)
        return {
            **summary,
            "capabilities": capabilities[:20],  # top 20
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }

    def all_tenants(self) -> list[str]:
        return sorted({e.tenant for e in self._events})


class RateLimiter:
    """Per-tenant, per-tool sliding-window rate limiter."""

    def __init__(self, *, max_calls: int = 100, window_seconds: float = 60.0):
        self._max = max_calls
        self._window = window_seconds
        self._calls: dict[tuple[str, str], list[float]] = {}

    def _key(self, tenant: str, tool: str) -> tuple[str, str]:
        return (tenant, tool)

    def _prune(self, key: tuple[str, str], now: float) -> None:
        """Remove calls outside the sliding window."""
        if key in self._calls:
            self._calls[key] = [
                t for t in self._calls[key] if now - t < self._window
            ]

    def check(self, tenant: str, tool: str) -> bool:
        """Check if a call is allowed. Records the call if it is."""
        key = self._key(tenant, tool)
        now = time.monotonic()
        self._prune(key, now)
        calls = self._calls.get(key, [])
        if len(calls) >= self._max:
            return False
        calls.append(now)
        self._calls[key] = calls
        return True

    def check_with_details(self, tenant: str, tool: str) -> dict:
        """Check with retry-after information for rate-limited responses."""
        key = self._key(tenant, tool)
        now = time.monotonic()
        self._prune(key, now)
        calls = self._calls.get(key, [])
        if len(calls) >= self._max:
            oldest = min(calls) if calls else now
            retry_after = self._window - (now - oldest)
            return {
                "allowed": False,
                "retry_after_seconds": max(0.0, round(retry_after, 1)),
                "calls_in_window": len(calls),
                "max_calls": self._max,
            }
        calls.append(now)
        self._calls[key] = calls
        return {"allowed": True, "calls_in_window": len(calls),
                "max_calls": self._max}
