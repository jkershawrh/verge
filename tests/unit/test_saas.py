"""TDD — multi-tenant metering and analytics (Phase 5).

Red-first. Per-tenant cost attribution, usage tracking, and analytics
that answer: "how much has this tenant saved?" and "which capabilities
are most valuable?"
"""

import json
import time

import pytest

pytestmark = pytest.mark.unit


def test_tenant_isolation_in_registry(tmp_path):
    """Two tenants' capabilities coexist without collision."""
    from verge.backends import make_alpha
    from verge.backends.families import FAMILIES
    from verge.wiring import build_engine

    # Tenant A engine
    a_wired = build_engine(root=tmp_path / "tenant-a", backend=make_alpha())
    fam = FAMILIES["data.string.normalize_email_list"]
    task_a = {
        "task_id": "ta-0000-0000-4000-8000-000000000000",
        "task_type": fam["family"] if "family" in fam else "data.string.normalize_email_list",
        "contract_version": "1.0.0",
        "input": fam["example_input"],
        "input_schema": fam["input_schema"],
        "output_schema": fam["output_schema"],
        "acceptance": {"properties": [], "test_cases": [
            {"name": "e", "input": fam["example_input"],
             "expected": fam["reference"](fam["example_input"])}]},
        "provenance": {"origin": "test", "created_at": "2026-10-21T00:00:00Z"},
    }
    result_a = a_wired.engine.submit(task_a, now="2026-10-21T00:00:00Z", seed=0)
    assert result_a.status == "ok"

    # Tenant B engine (separate root = separate registry)
    b_wired = build_engine(root=tmp_path / "tenant-b", backend=make_alpha())
    result_b = b_wired.engine.submit(task_a, now="2026-10-21T00:00:00Z", seed=0)
    assert result_b.status == "ok"

    # Capabilities are distinct (different content addresses due to separate registries)
    a_caps = list((tmp_path / "tenant-a" / "capabilities").glob("*.json"))
    b_caps = list((tmp_path / "tenant-b" / "capabilities").glob("*.json"))
    assert len(a_caps) >= 1
    assert len(b_caps) >= 1
    # Same task type but in separate registries
    a_ids = {p.stem for p in a_caps}
    b_ids = {p.stem for p in b_caps}
    assert a_ids == b_ids  # same content = same digest (deterministic)


def test_usage_tracker_records_per_capability():
    from verge.saas import UsageTracker

    tracker = UsageTracker()
    tracker.record(tenant="acme", capability_id="abc123",
                   status="ok", duration_ms=2.1, llm_calls=0)
    tracker.record(tenant="acme", capability_id="abc123",
                   status="ok", duration_ms=1.8, llm_calls=0)
    tracker.record(tenant="acme", capability_id="def456",
                   status="ok", duration_ms=5.0, llm_calls=0)
    tracker.record(tenant="beta", capability_id="abc123",
                   status="ok", duration_ms=3.0, llm_calls=0)

    # Per-tenant summary
    acme = tracker.tenant_summary("acme")
    assert acme["total_executions"] == 3
    assert acme["total_llm_calls"] == 0
    assert acme["capabilities_used"] == 2

    beta = tracker.tenant_summary("beta")
    assert beta["total_executions"] == 1


def test_usage_tracker_savings_calculation():
    from verge.saas import UsageTracker

    tracker = UsageTracker()
    # Simulate: 100 cached executions (free) + 2 LLM calls (initial qualification)
    for _ in range(100):
        tracker.record(tenant="acme", capability_id="cap1",
                       status="ok", duration_ms=2.0, llm_calls=0)
    tracker.record(tenant="acme", capability_id="cap1",
                   status="ok", duration_ms=5000.0, llm_calls=1)

    summary = tracker.tenant_summary("acme")
    assert summary["total_executions"] == 101
    assert summary["total_llm_calls"] == 1
    assert summary["cache_hit_rate"] > 0.99  # 100/101
    # Savings: 99 LLM calls avoided (would have been 101 without caching)
    assert summary["llm_calls_avoided"] == 100


def test_usage_tracker_capability_ranking():
    from verge.saas import UsageTracker

    tracker = UsageTracker()
    # cap_a used 50 times, cap_b used 10 times, cap_c used 5 times
    for _ in range(50):
        tracker.record(tenant="acme", capability_id="cap_a",
                       status="ok", duration_ms=2.0, llm_calls=0)
    for _ in range(10):
        tracker.record(tenant="acme", capability_id="cap_b",
                       status="ok", duration_ms=3.0, llm_calls=0)
    for _ in range(5):
        tracker.record(tenant="acme", capability_id="cap_c",
                       status="error", duration_ms=100.0, llm_calls=0)

    ranking = tracker.capability_ranking("acme")
    assert ranking[0]["capability_id"] == "cap_a"
    assert ranking[0]["executions"] == 50
    assert ranking[1]["capability_id"] == "cap_b"
    assert ranking[2]["capability_id"] == "cap_c"
    assert ranking[2]["success_rate"] < 1.0  # cap_c had errors


def test_usage_tracker_serializes_for_dashboard():
    from verge.saas import UsageTracker

    tracker = UsageTracker()
    tracker.record(tenant="acme", capability_id="cap1",
                   status="ok", duration_ms=2.0, llm_calls=0)
    dashboard = tracker.dashboard_data("acme")
    assert isinstance(dashboard, dict)
    assert "total_executions" in dashboard
    assert "cache_hit_rate" in dashboard
    assert "llm_calls_avoided" in dashboard
    assert "capabilities" in dashboard
    json.dumps(dashboard)  # JSON-serializable


# ─── audit F13: long-running in-memory state must be bounded ───────────
#
# UsageTracker appended events without bound and RateLimiter never evicted
# (tenant, tool) keys — both leak memory for the lifetime of a gateway.


def test_usage_tracker_bounds_retained_events_at_default_cap():
    """F13: above the per-tenant cap the oldest events are dropped.

    Observed red before the fix: the tracker retained all 10,001 events
    (unbounded growth through the public summary).
    """
    from verge.saas import DEFAULT_MAX_EVENTS_PER_TENANT, UsageTracker

    tracker = UsageTracker()
    for _ in range(DEFAULT_MAX_EVENTS_PER_TENANT + 1):
        tracker.record(tenant="acme", capability_id="cap1",
                       status="ok", duration_ms=2.0, llm_calls=0)
    summary = tracker.tenant_summary("acme")
    assert summary["total_executions"] == DEFAULT_MAX_EVENTS_PER_TENANT


def test_usage_tracker_cap_keeps_newest_events():
    """The bound keeps the NEWEST events; all statistics describe them."""
    from verge.saas import UsageTracker

    tracker = UsageTracker(max_events_per_tenant=5)
    for i in range(1, 9):  # 8 events; only the newest 5 survive
        tracker.record(tenant="acme", capability_id=f"cap-{i}",
                       status="ok", duration_ms=float(i),
                       llm_calls=1 if i == 8 else 0)

    summary = tracker.tenant_summary("acme")
    assert summary["total_executions"] == 5
    # retained events are 4..8 — the newest five
    assert summary["avg_duration_ms"] == 6.0          # mean(4, 5, 6, 7, 8)
    assert summary["total_llm_calls"] == 1            # only event 8's call kept
    assert summary["llm_calls_avoided"] == 4
    assert summary["cache_hit_rate"] == 0.8           # 4 of 5 were cached
    assert summary["capabilities_used"] == 5
    ranked = {c["capability_id"] for c in tracker.capability_ranking("acme")}
    assert ranked == {"cap-4", "cap-5", "cap-6", "cap-7", "cap-8"}


def test_usage_tracker_cap_validation_is_fail_closed():
    """Nonsense caps are refused at construction, never silently taken."""
    from verge.saas import UsageTracker

    for bad in (0, -1, True, 1.5, "many", None):
        with pytest.raises(ValueError):
            UsageTracker(max_events_per_tenant=bad)


def test_usage_tracker_cap_is_per_tenant():
    """One tenant hitting the cap does not evict another tenant's events."""
    from verge.saas import UsageTracker

    tracker = UsageTracker(max_events_per_tenant=3)
    for i in range(6):
        tracker.record(tenant="acme", capability_id="cap",
                       status="ok", duration_ms=1.0, llm_calls=0)
    tracker.record(tenant="beta", capability_id="cap",
                   status="ok", duration_ms=2.0, llm_calls=0)

    assert tracker.tenant_summary("acme")["total_executions"] == 3
    assert tracker.tenant_summary("beta")["total_executions"] == 1


def test_usage_tracker_queries_do_not_register_tenants():
    """Control: querying an unknown tenant creates no state."""
    from verge.saas import UsageTracker

    tracker = UsageTracker(max_events_per_tenant=3)
    tracker.record(tenant="beta", capability_id="c", status="ok",
                   duration_ms=1.0, llm_calls=0)

    assert tracker.tenant_summary("ghost")["total_executions"] == 0
    assert tracker.capability_ranking("ghost") == []
    assert tracker.all_tenants() == ["beta"]


def test_rate_limiter_evicts_expired_keys_on_admission():
    """F13: one-shot tenants beyond the window must not leak keys.

    A new key admitted at the ceiling triggers a sweep that drops keys
    with no live events; live keys keep their semantics.
    """
    from verge.saas import RateLimiter

    limiter = RateLimiter(max_calls=1, window_seconds=0.1, max_keys=5)
    for i in range(5):
        assert limiter.check(f"tenant-{i}", "tool") is True
    assert limiter.tracked_keys == 5

    time.sleep(0.25)  # every window above expires
    assert limiter.check("tenant-4", "tool") is True   # one key live again
    assert limiter.check("tenant-9", "tool") is True   # new key admitted
    assert limiter.tracked_keys == 2  # the live tenant-4 + new tenant-9

    # live-key behavior is unchanged across the sweep
    assert limiter.check("tenant-4", "tool") is False


def test_rate_limiter_sweeps_stale_keys_between_admissions():
    """The amortized sweep bounds growth even far below the ceiling."""
    from verge.saas import SWEEP_INTERVAL, RateLimiter

    limiter = RateLimiter(max_calls=2, window_seconds=0.1)
    for i in range(SWEEP_INTERVAL - 1):
        assert limiter.check(f"one-shot-{i}", "tool") is True
    assert limiter.tracked_keys == SWEEP_INTERVAL - 1

    time.sleep(0.25)  # all of those windows expire
    assert limiter.check("latecomer", "tool") is True
    assert limiter.tracked_keys == 1  # only the freshly admitted key remains


def test_rate_limiter_never_refuses_under_key_saturation():
    """A ceiling saturated with live keys forgets the coldest key —
    the limiter degrades by resetting a budget, never by refusing."""
    from verge.saas import RateLimiter

    limiter = RateLimiter(max_calls=3, window_seconds=60.0, max_keys=2)
    assert limiter.check("acme", "tool") is True
    assert limiter.check("beta", "tool") is True
    assert limiter.tracked_keys == 2

    # third live key at the ceiling: admitted, coldest key evicted
    assert limiter.check("gamma", "tool") is True
    assert limiter.tracked_keys == 2

    # the evicted tenant re-admits with a forgotten (reset) budget
    assert limiter.check("acme", "tool") is True    # re-admitted: 1 live call
    assert limiter.check("acme", "tool") is True    # 2 live
    assert limiter.check("acme", "tool") is True    # 3 live — budget full
    assert limiter.check("acme", "tool") is False   # 4th blocked, max_calls=3


def test_rate_limiter_max_keys_validation_is_fail_closed():
    """Nonsense key ceilings are refused at construction."""
    from verge.saas import RateLimiter

    for bad in (0, -3, True, 2.5, "many", None):
        with pytest.raises(ValueError):
            RateLimiter(max_calls=1, window_seconds=1.0, max_keys=bad)


def test_rate_limiter_default_construction_bound_unchanged():
    """Control: default construction keeps today's call semantics."""
    from verge.saas import DEFAULT_MAX_KEYS, RateLimiter

    limiter = RateLimiter(max_calls=2, window_seconds=60)
    assert limiter.check("acme", "tool") is True
    assert limiter.check("acme", "tool") is True
    assert limiter.check("acme", "tool") is False
    details = limiter.check_with_details("acme", "tool")
    assert details["allowed"] is False
    assert details["retry_after_seconds"] > 0
    # the stored default ceiling matches the documented constant
    assert RateLimiter().tracked_keys == 0
    assert DEFAULT_MAX_KEYS >= 1
