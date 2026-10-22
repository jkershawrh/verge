"""TDD — Loop 5 feedback wiring: cross-component learning.

Red-first. When VERGE executes a capability, the outcome should flow to:
1. Cascade's memory (reinforce or weaken the signal classification)
2. eval-cards' model qualification (update the proposer's success rate)
3. VEF's value measurement (track savings)

This is the wiring that makes the system self-improving as a whole.
"""

import pytest

pytestmark = pytest.mark.unit


def test_feedback_collector_records_execution_outcomes():
    from verge.feedback import FeedbackCollector

    collector = FeedbackCollector()
    collector.record_execution(
        tenant="acme",
        capability_id="abc123",
        task_type="observability.enrich_pod_alert",
        status="ok",
        llm_calls=0,
        duration_ms=2.1,
        proposer_model="claude-haiku-4.5",
    )
    collector.record_execution(
        tenant="acme",
        capability_id="abc123",
        task_type="observability.enrich_pod_alert",
        status="ok",
        llm_calls=0,
        duration_ms=1.8,
        proposer_model="claude-haiku-4.5",
    )
    collector.record_execution(
        tenant="acme",
        capability_id="abc123",
        task_type="observability.enrich_pod_alert",
        status="error",
        llm_calls=0,
        duration_ms=5000.0,
        proposer_model="claude-haiku-4.5",
    )

    # Cascade feedback: signal type outcome
    cascade_feedback = collector.cascade_feedback("observability.enrich_pod_alert")
    assert cascade_feedback["total_executions"] == 3
    assert cascade_feedback["successful"] == 2
    assert cascade_feedback["success_rate"] < 1.0  # one failure

    # eval-cards feedback: model qualification update
    model_feedback = collector.model_feedback("claude-haiku-4.5")
    assert model_feedback["capability_admission_rate"] is not None
    assert model_feedback["total_outcomes"] == 3

    # VEF feedback: value measurement
    value = collector.value_feedback("acme")
    assert value["llm_calls_avoided"] == 3  # all were cached (llm_calls=0)


def test_feedback_collector_model_reliability():
    from verge.feedback import FeedbackCollector

    collector = FeedbackCollector()
    # Model A: 8 successes, 2 failures → 80% success rate
    for i in range(8):
        collector.record_execution(
            tenant="t", capability_id=f"cap_{i}", task_type="tt",
            status="ok", llm_calls=0, duration_ms=1.0,
            proposer_model="model_a",
        )
    for i in range(2):
        collector.record_execution(
            tenant="t", capability_id=f"cap_{i}", task_type="tt",
            status="error", llm_calls=0, duration_ms=1.0,
            proposer_model="model_a",
        )
    # Model B: 3 successes, 7 failures → 30% success rate
    for i in range(3):
        collector.record_execution(
            tenant="t", capability_id=f"cap_{i}", task_type="tt",
            status="ok", llm_calls=0, duration_ms=1.0,
            proposer_model="model_b",
        )
    for i in range(7):
        collector.record_execution(
            tenant="t", capability_id=f"cap_{i}", task_type="tt",
            status="error", llm_calls=0, duration_ms=1.0,
            proposer_model="model_b",
        )

    # Model ranking should prefer model_a
    ranking = collector.model_ranking()
    assert ranking[0]["model"] == "model_a"
    assert ranking[0]["capability_admission_rate"] == 0.8
    assert ranking[1]["model"] == "model_b"
    assert ranking[1]["capability_admission_rate"] == 0.3


def test_feedback_collector_serializes_for_kafka():
    """Feedback events should be JSON-serializable for Kafka publishing."""
    import json

    from verge.feedback import FeedbackCollector

    collector = FeedbackCollector()
    collector.record_execution(
        tenant="acme", capability_id="cap1", task_type="tt",
        status="ok", llm_calls=0, duration_ms=2.0,
        proposer_model="model_x",
    )
    events = collector.pending_events()
    assert len(events) >= 1
    for event in events:
        json.dumps(event)  # must be serializable


def test_feedback_collector_clears_after_drain():
    from verge.feedback import FeedbackCollector

    collector = FeedbackCollector()
    collector.record_execution(
        tenant="t", capability_id="c", task_type="tt",
        status="ok", llm_calls=0, duration_ms=1.0,
        proposer_model="m",
    )
    assert len(collector.pending_events()) >= 1
    collector.drain()
    assert len(collector.pending_events()) == 0
    # But aggregated stats survive the drain
    assert collector.model_feedback("m")["total_outcomes"] == 1
