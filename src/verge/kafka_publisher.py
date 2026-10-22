"""Kafka event publisher — Loop 5 → Kafka wiring.

Publishes events to Kafka topics. In the prototype (no Kafka cluster),
events are written to local JSONL files that mirror the topic structure.
In production, swap the transport for confluent-kafka or aiokafka —
the interface is identical.

Every event gets the standard envelope (verge.event-envelope):
- event_id: unique identifier
- event_type: dot-notation type
- timestamp: RFC 3339
- source: "verge" (or configurable)
- payload: the original event data
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path


class EventPublisher:
    """Publishes events to Kafka topics (prototype: local JSONL files)."""

    def __init__(self, *, root: Path, source: str = "verge"):
        self._root = Path(root)
        self._root.mkdir(parents=True, exist_ok=True)
        self._source = source

    def publish(self, topic: str, event: dict) -> dict:
        """Publish an event to a topic. Returns the enveloped event."""
        enveloped = {
            "event_id": str(uuid.uuid4()),
            "event_type": event.get("event_type", topic.replace(".", "_")),
            "source": self._source,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            **event,  # original payload fields at top level
        }
        topic_file = self._root / f"{topic}.jsonl"
        with open(topic_file, "a") as fh:
            fh.write(json.dumps(enveloped, sort_keys=True, default=str) + "\n")
        return enveloped

    def topics(self) -> list[str]:
        """List all topics that have been written to."""
        return sorted(
            p.stem for p in self._root.glob("*.jsonl") if p.is_file()
        )

    def read_topic(self, topic: str) -> list[dict]:
        """Read all events from a topic (for testing/debugging)."""
        topic_file = self._root / f"{topic}.jsonl"
        if not topic_file.exists():
            return []
        return [
            json.loads(line)
            for line in topic_file.read_text().splitlines()
            if line.strip()
        ]
