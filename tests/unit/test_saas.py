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
