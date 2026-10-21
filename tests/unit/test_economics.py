"""TDD — economics: the cost ledger behind 'total cost per verified task'."""

import pytest

pytestmark = pytest.mark.unit


def test_empty_ledger_has_zero_totals():
    from verge.economics import CostLedger

    ledger = CostLedger()
    assert ledger.totals() == {
        "duration_ms": 0.0,
        "llm_calls": 0,
        "llm_tokens_in": 0,
        "llm_tokens_out": 0,
        "events": 0,
    }


def test_record_aggregates_per_component():
    from verge.economics import CostLedger

    ledger = CostLedger()
    ledger.record("t1", "classify", duration_ms=1.5)
    ledger.record("t1", "classify", duration_ms=0.5)
    ledger.record("t1", "llm_solve", duration_ms=10.0, llm_calls=1,
                  llm_tokens_in=800, llm_tokens_out=120)
    totals = ledger.totals()
    assert totals["duration_ms"] == pytest.approx(12.0)
    assert totals["llm_calls"] == 1
    assert totals["llm_tokens_in"] == 800
    assert totals["events"] == 3
    by_component = ledger.totals_by_component()
    assert by_component["classify"]["duration_ms"] == pytest.approx(2.0)
    assert by_component["llm_solve"]["llm_tokens_in"] == 800


def test_per_task_totals():
    from verge.economics import CostLedger

    ledger = CostLedger()
    ledger.record("t1", "classify", duration_ms=1.0)
    ledger.record("t2", "execute", duration_ms=2.0)
    ledger.record("t1", "execute", duration_ms=3.0)
    t1 = ledger.totals(task_id="t1")
    assert t1["duration_ms"] == pytest.approx(4.0)
    assert t1["events"] == 2
    assert ledger.totals(task_id="t2")["events"] == 1


def test_snapshot_preserves_append_order_and_serializes():
    from verge.economics import CostLedger
    from verge.hashing import canonical_json

    ledger = CostLedger()
    ledger.record("t1", "classify", duration_ms=1.0)
    ledger.record("t1", "execute", duration_ms=2.0)
    snap = ledger.snapshot()
    assert [e["component"] for e in snap] == ["classify", "execute"]
    canonical_json(snap)  # JSON-serializable


def test_cost_per_verified_task_counts_only_ok_executions():
    from verge.economics import CostLedger

    ledger = CostLedger()
    ledger.record("t1", "classify", duration_ms=1.0)
    ledger.record("t1", "execute", duration_ms=2.0, status="ok")
    ledger.record("t2", "execute", duration_ms=2.0, status="error")
    cpvt = ledger.cost_per_verified_task()
    # t1 total (3.0ms) counted; t2 (error) excluded from verified tasks
    assert cpvt["verified_tasks"] == 1
    assert cpvt["total_cost_ms"] == pytest.approx(3.0)
    assert cpvt["cost_ms_per_verified_task"] == pytest.approx(3.0)
