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
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any

#: Default bound on usage events retained per tenant (audit F13): a
#: long-running gateway must not accumulate memory without limit.
DEFAULT_MAX_EVENTS_PER_TENANT = 10_000

#: Default ceiling on tracked (tenant, tool) rate-limit windows (audit
#: F13): one key per distinct pair, live or expired-but-unswept.
DEFAULT_MAX_KEYS = 10_000

#: Distinct-key admissions between full sweeps of expired windows
#: (audit F13): bounds sweep cost to O(stored keys) once per
#: SWEEP_INTERVAL admissions — amortized O(keys / admissions) per call.
SWEEP_INTERVAL = 256


@dataclass
class UsageEvent:
    tenant: str
    capability_id: str
    status: str  # "ok" | "error" | "rejected"
    duration_ms: float
    llm_calls: int
    timestamp: float = field(default_factory=time.time)


class UsageTracker:
    """Per-tenant usage tracking and analytics.

    Retained events are bounded per tenant (audit F13):
    ``max_events_per_tenant`` (default ``DEFAULT_MAX_EVENTS_PER_TENANT``)
    keeps only the newest N recorded events per tenant, so a
    long-running gateway does not accumulate memory without bound.
    There are no separate all-time aggregate counters — every statistic
    below is computed over the retained (newest) events only. Once a
    tenant passes the cap its oldest events are dropped and its
    reported numbers describe the retained window, not full history.
    """

    def __init__(self, *, max_events_per_tenant: int = DEFAULT_MAX_EVENTS_PER_TENANT):
        if (
            isinstance(max_events_per_tenant, bool)
            or not isinstance(max_events_per_tenant, int)
        ):
            raise ValueError(
                "max_events_per_tenant must be an integer > 0, got "
                f"{max_events_per_tenant!r}"
            )
        if max_events_per_tenant <= 0:
            raise ValueError(
                "max_events_per_tenant must be an integer > 0, got "
                f"{max_events_per_tenant}"
            )
        self._max_events_per_tenant = max_events_per_tenant
        self._events: dict[str, deque[UsageEvent]] = {}

    def record(
        self,
        *,
        tenant: str,
        capability_id: str,
        status: str,
        duration_ms: float,
        llm_calls: int,
    ) -> None:
        tenant_events = self._events.get(tenant)
        if tenant_events is None:
            tenant_events = deque(maxlen=self._max_events_per_tenant)
            self._events[tenant] = tenant_events
        tenant_events.append(UsageEvent(
            tenant=tenant, capability_id=capability_id,
            status=status, duration_ms=duration_ms, llm_calls=llm_calls,
        ))

    def _tenant_events(self, tenant: str) -> list[UsageEvent]:
        return list(self._events.get(tenant, ()))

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
        """Tenants with at least one retained event (sorted)."""
        return sorted(self._events)


class RateLimiter:
    """Per-tenant, per-tool sliding-window rate limiter.

    The window store is bounded (audit F13): keys with no live events
    are evicted by an amortized sweep — run every ``SWEEP_INTERVAL``
    distinct-key admissions, and on every admission while the store
    sits at its ``max_keys`` ceiling. If the ceiling is saturated with
    LIVE keys, the least recently active one is evicted to admit the
    new key: the limiter degrades by forgetting a cold window budget,
    never by refusing a live caller outright.
    """

    def __init__(self, *, max_calls: int = 100, window_seconds: float = 60.0,
                 max_keys: int = DEFAULT_MAX_KEYS):
        if isinstance(max_keys, bool) or not isinstance(max_keys, int):
            raise ValueError(f"max_keys must be an integer > 0, got {max_keys!r}")
        if max_keys <= 0:
            raise ValueError(f"max_keys must be an integer > 0, got {max_keys}")
        self._max = max_calls
        self._window = window_seconds
        self._max_keys = max_keys
        self._calls: dict[tuple[str, str], list[float]] = {}
        self._admissions = 0

    @property
    def tracked_keys(self) -> int:
        """(tenant, tool) windows currently stored — live ones plus any
        that expired but have not yet been swept."""
        return len(self._calls)

    def _key(self, tenant: str, tool: str) -> tuple[str, str]:
        return (tenant, tool)

    def _prune(self, key: tuple[str, str], now: float) -> None:
        """Remove calls outside the sliding window."""
        if key in self._calls:
            self._calls[key] = [
                t for t in self._calls[key] if now - t < self._window
            ]

    def _sweep(self, now: float) -> int:
        """Drop keys with no live events; tighten partially-expired ones.

        Returns the number of keys dropped (audit F13: expired keys are
        never retained forever).
        """
        dropped = 0
        for key in list(self._calls):
            calls = self._calls[key]
            live = [t for t in calls if now - t < self._window]
            if not live:
                del self._calls[key]
                dropped += 1
            elif len(live) != len(calls):
                self._calls[key] = live
        return dropped

    def _admit(self, key: tuple[str, str], now: float) -> None:
        """Store a new key, bounding the key space (audit F13).

        Amortized sweep first (every SWEEP_INTERVAL admissions), then
        the ceiling: drop expired keys, and if the store is still
        saturated with live keys, evict the least recently active one —
        forgetting a cold window beats refusing a live caller.
        """
        self._admissions += 1
        if self._admissions % SWEEP_INTERVAL == 0:
            self._sweep(now)
        if len(self._calls) >= self._max_keys:
            self._sweep(now)
            while len(self._calls) >= self._max_keys:
                coldest = min(self._calls, key=lambda k: self._calls[k][-1])
                del self._calls[coldest]
        self._calls[key] = []

    def check(self, tenant: str, tool: str) -> bool:
        """Check if a call is allowed. Records the call if it is."""
        key = self._key(tenant, tool)
        now = time.monotonic()
        self._prune(key, now)
        calls = self._calls.get(key, [])
        if len(calls) >= self._max:
            return False
        if key not in self._calls:
            self._admit(key, now)
            calls = self._calls[key]
        calls.append(now)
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
        if key not in self._calls:
            self._admit(key, now)
            calls = self._calls[key]
        calls.append(now)
        return {"allowed": True, "calls_in_window": len(calls),
                "max_calls": self._max}
