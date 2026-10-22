"""L2 adapter: VERGE tasks as Cascade signals (domain-consumer pattern, D-004).

Semantics preserved from Cascade: stage-ordered deterministic agents, CLASSIFY
decisions carry classification + confidence, fail-open safety (the pipeline
never lets an agent suppress high/critical severity), and no-decision signals
fall through. VERGE owns the domain agent (known task-family recognition,
stage 2 — the same stage Cascade's PatternClassifier occupies for
observability signals). Cascade's observability-shaped nano agents are NOT
run over task signals; that is a documented integration decision.

Two lanes, one contract:
- ``cascade-pipeline`` — runs the real installed ``cascade_compression``
  package (pinned @3efd16e, Apache-2.0) with the VERGE domain agent
  registered as the only pipeline agent.
- ``verge-compat-lane`` — dependency-free lane implementing identical
  classification semantics for hermetic use.

Both lanes must agree on VERGE tasks (tested in unit + CBT suites).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from verge.hashing import digest_json

CASCADE_PIN = "3efd16e"
COMPAT_LANE_VERSION = "1"

_PRIORITY_TO_SEVERITY = {
    "info": "info",
    "low": "low",
    "medium": "medium",
    "high": "high",
    "critical": "critical",
}


def task_to_signal(task: dict) -> dict:
    """Map a ``verge.task`` dict onto a Cascade Signal-shaped dict."""
    return {
        "signal_id": task.get("task_id", ""),
        "signal_type": task["task_type"],
        "severity": _PRIORITY_TO_SEVERITY.get(
            task.get("priority", "medium"), "medium"
        ),
        "source": "verge",
        "content": {
            "task_id": task["task_id"],
            "input_digest": digest_json(task.get("input")),
            "task_digest": digest_json(task),
            "input_schema_digest": digest_json(task.get("input_schema", {})),
            "output_schema_digest": digest_json(task.get("output_schema", {})),
        },
        "labels": {
            "domain": "verge",
            "tenant": task.get("provenance", {}).get("tenant", "default"),
        },
        "namespace": "",
        "cluster": "",
    }


@dataclass(frozen=True)
class Classification:
    """L2 outcome for a task: which lane handles it and why."""

    task_type: str
    known_pattern: bool
    lane: str  # "registry" | "generative"
    capability_hint: dict | None
    confidence: float
    decision_source: str
    duration_ms: float


def _sig_field(signal: Any, name: str) -> Any:
    """Read a field from a Cascade Signal object or a signal dict."""
    value = getattr(signal, name, None)
    if value is None and isinstance(signal, dict):
        value = signal.get(name)
    return value


class VergeTaskAgent:
    """Cascade domain agent recognizing known VERGE task families.

    Implements the ``CascadeAgent`` protocol (name, stage, process) so it can
    be registered in a real ``CascadePipeline``. Accepts both real Signal
    objects and signal-shaped dicts, so the compat lane reuses the identical
    decision logic.
    """

    def __init__(self, known_task_types: set[str]):
        self.name = "verge_task_pattern"
        self.stage = 2
        self._known = set(known_task_types)

    def process(self, signals: list) -> list:
        from cascade_compression.cascade.protocol import CascadeDecision, Outcome

        decisions = []
        for s in signals:
            if _sig_field(s, "signal_type") in self._known:
                decisions.append(
                    CascadeDecision(
                        signal_id=_sig_field(s, "signal_id"),
                        agent_name=self.name,
                        outcome=Outcome.CLASSIFY,
                        confidence=0.9,
                        evidence="known task family (registry signature present)",
                        classification=_sig_field(s, "signal_type"),
                        metadata={"domain": "verge"},
                    )
                )
        return decisions


def _cascade_available() -> bool:
    try:
        import cascade_compression  # noqa: F401

        return True
    except ImportError:
        return False


def _to_cascade_signal(task: dict):
    from cascade_compression.cascade.protocol import Signal

    d = task_to_signal(task)
    try:
        sid = UUID(str(d["signal_id"]))
    except (ValueError, AttributeError, TypeError):
        sid = uuid5(NAMESPACE_URL, f"verge:{d['signal_id']}")
    return Signal(
        signal_id=sid,
        signal_type=d["signal_type"],
        severity=d["severity"],
        source=d["source"],
        content=d["content"],
        labels=d["labels"],
        namespace=d["namespace"],
        cluster=d["cluster"],
    )


def _capability_hint(task: dict) -> dict:
    return {
        "task_type": task["task_type"],
        "input_schema_digest": digest_json(task.get("input_schema", {})),
        "output_schema_digest": digest_json(task.get("output_schema", {})),
    }


def classify_task(
    task: dict,
    *,
    known_task_types: set[str],
    use_pipeline: bool | None = None,
) -> Classification:
    """Classify a task into the registry or generative lane.

    ``use_pipeline``: None = auto-detect the installed cascade package;
    True = require the real pipeline; False = force the compat lane.
    """
    start = time.monotonic()
    known_types = set(known_task_types)
    task_type = task["task_type"]
    known = task_type in known_types
    hint = _capability_hint(task) if known else None
    confidence = 0.9 if known else 0.0

    if use_pipeline is None:
        use_pipeline = _cascade_available()

    if use_pipeline:
        if not _cascade_available():
            raise RuntimeError(
                "use_pipeline=True but cascade_compression is not installed"
            )
        source = f"cascade-pipeline@{CASCADE_PIN}"
        from cascade_compression.cascade.pipeline import CascadePipeline
        from cascade_compression.cascade.protocol import Outcome

        pipeline = CascadePipeline(agents=[VergeTaskAgent(known_types)])
        result = pipeline.run([_to_cascade_signal(task)])
        matched = any(
            d.outcome == Outcome.CLASSIFY and d.classification == task_type
            for d in result.decisions
        )
        # The pipeline is authoritative (defense in depth against the
        # precheck disagreeing with the registered agent).
        known = matched
        if not matched:
            hint = None
            confidence = 0.0
    else:
        source = f"verge-compat-lane@{COMPAT_LANE_VERSION}"
        # Same logic as VergeTaskAgent.process, inlined: classify when the
        # signal type is a known task family. Deliberately does NOT build
        # cascade protocol objects — the compat lane must work without the
        # cascade_compression package installed (e.g. the container image,
        # where Cascade is deliberately optional).
        signal = task_to_signal(task)
        matched = signal["signal_type"] in known_types
        known = matched
        if not matched:
            hint = None
            confidence = 0.0

    duration_ms = (time.monotonic() - start) * 1000.0
    return Classification(
        task_type=task_type,
        known_pattern=known,
        lane="registry" if known else "generative",
        capability_hint=hint,
        confidence=confidence,
        decision_source=source,
        duration_ms=duration_ms,
    )
