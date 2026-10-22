"""TDD — Kafka event publisher (Loop 5 → Kafka wiring).

Red-first. The FeedbackCollector drains events; this publisher sends them
to Kafka topics. In the prototype (no Kafka cluster), events are logged
to a local file that mirrors the topic structure. In production, swap
the transport for confluent-kafka or aiokafka.
"""

import json
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit


def test_event_publisher_writes_to_topic_files(tmp_path):
    from verge.kafka_publisher import EventPublisher

    publisher = EventPublisher(root=tmp_path)
    publisher.publish("tasks.completed", {
        "event_type": "task.completed",
        "tenant": "acme",
        "capability_id": "cap1",
        "status": "ok",
        "llm_calls": 0,
    })
    publisher.publish("tasks.completed", {
        "event_type": "task.completed",
        "tenant": "acme",
        "capability_id": "cap2",
        "status": "ok",
        "llm_calls": 0,
    })
    publisher.publish("model.performance", {
        "event_type": "model.qualified",
        "model": "claude-haiku-4.5",
        "admission_rate": 0.85,
    })

    # Events written to topic files
    tasks_file = tmp_path / "tasks.completed.jsonl"
    model_file = tmp_path / "model.performance.jsonl"
    assert tasks_file.exists()
    assert model_file.exists()

    tasks = [json.loads(l) for l in tasks_file.read_text().splitlines()]
    assert len(tasks) == 2
    assert all(t["event_type"] == "task.completed" for t in tasks)

    models = [json.loads(l) for l in model_file.read_text().splitlines()]
    assert len(models) == 1
    assert models[0]["model"] == "claude-haiku-4.5"


def test_event_publisher_envelopes_events(tmp_path):
    """Every event gets the standard envelope (event_id, timestamp, source)."""
    from verge.kafka_publisher import EventPublisher

    publisher = EventPublisher(root=tmp_path)
    publisher.publish("tasks.completed", {"capability_id": "cap1"})

    events = [json.loads(l) for l in
              (tmp_path / "tasks.completed.jsonl").read_text().splitlines()]
    event = events[0]
    assert "event_id" in event  # envelope adds unique ID
    assert "timestamp" in event  # envelope adds timestamp
    assert event["capability_id"] == "cap1"  # original payload preserved


def test_feedback_drain_to_publisher(tmp_path):
    """The full Loop 5 wiring: FeedbackCollector.drain() → EventPublisher."""
    from verge.feedback import FeedbackCollector
    from verge.kafka_publisher import EventPublisher

    collector = FeedbackCollector()
    publisher = EventPublisher(root=tmp_path)

    # Record some executions
    collector.record_execution(
        tenant="acme", capability_id="cap1", task_type="enrich",
        status="ok", llm_calls=0, duration_ms=2.0,
        proposer_model="model_a",
    )
    collector.record_execution(
        tenant="acme", capability_id="cap1", task_type="enrich",
        status="ok", llm_calls=0, duration_ms=1.8,
        proposer_model="model_a",
    )

    # Drain → publish (the Loop 5 wiring)
    events = collector.drain()
    for event in events:
        publisher.publish("tasks.completed", event)

    # Verify the topic file has the events
    tasks = [json.loads(l) for l in
             (tmp_path / "tasks.completed.jsonl").read_text().splitlines()]
    assert len(tasks) == 2

    # Aggregated stats survive the drain
    assert collector.model_feedback("model_a")["total_outcomes"] == 2


def test_event_publisher_topic_listing(tmp_path):
    from verge.kafka_publisher import EventPublisher

    publisher = EventPublisher(root=tmp_path)
    publisher.publish("signals.raw", {"signal_type": "test"})
    publisher.publish("tasks.completed", {"capability_id": "c"})

    topics = publisher.topics()
    assert "signals.raw" in topics
    assert "tasks.completed" in topics
