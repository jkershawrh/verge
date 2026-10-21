"""TDD — L2 Cascade adapter.

Red-first: written and observed failing before verge.cascade existed.

Semantics under test (D-004): VERGE is a domain consumer of the Cascade
pipeline. Tasks map onto Signals (task_type→signal_type, priority→severity);
a VERGE domain agent (stage 2) recognizes known task families (CLASSIFY);
unknown families produce no decision → generative lane. The real
cascade-compression pipeline (pinned @3efd16e) and the dependency-free
compatible lane must agree on VERGE tasks.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
GOLDEN_TASK = json.loads(
    (REPO / "contracts" / "examples" / "task.valid.json").read_text()
)


def test_task_to_signal_maps_contract_fields():
    from verge.cascade import task_to_signal

    signal = task_to_signal(GOLDEN_TASK)
    assert signal["signal_type"] == "data.string.normalize_email_list"
    assert signal["severity"] == "low"  # priority → severity
    assert signal["source"] == "verge"
    assert signal["labels"]["domain"] == "verge"
    assert signal["content"]["task_id"] == GOLDEN_TASK["task_id"]
    # content must be JSON-serializable dict (Cascade contract)
    json.dumps(signal["content"])


def test_task_to_signal_defaults_missing_priority_to_medium():
    from verge.cascade import task_to_signal

    task = dict(GOLDEN_TASK)
    del task["priority"]
    signal = task_to_signal(task)
    assert signal["severity"] == "medium"


def test_task_to_signal_is_digest_stable():
    from verge.cascade import task_to_signal
    from verge.hashing import digest_json

    a = task_to_signal(GOLDEN_TASK)
    b = task_to_signal(json.loads(json.dumps(GOLDEN_TASK)))
    da = {k: v for k, v in a.items() if k != "signal_id"}
    db = {k: v for k, v in b.items() if k != "signal_id"}
    assert digest_json(da) == digest_json(db)


def test_domain_agent_classifies_known_family():
    from cascade_compression.cascade.protocol import Outcome

    from verge.cascade import VergeTaskAgent, task_to_signal

    agent = VergeTaskAgent(known_task_types={"data.string.normalize_email_list"})
    signal = task_to_signal(GOLDEN_TASK)
    decisions = agent.process([signal])
    assert len(decisions) == 1
    d = decisions[0]
    assert d.outcome == Outcome.CLASSIFY
    assert d.classification == "data.string.normalize_email_list"
    assert 0.0 <= d.confidence <= 1.0


def test_domain_agent_no_decision_for_unknown_family():
    from verge.cascade import VergeTaskAgent, task_to_signal

    agent = VergeTaskAgent(known_task_types={"data.other.family"})
    signal = task_to_signal(GOLDEN_TASK)
    assert agent.process([signal]) == []


def test_classify_task_known_family_routes_to_registry_lane():
    from verge.cascade import classify_task

    result = classify_task(
        GOLDEN_TASK, known_task_types={"data.string.normalize_email_list"}
    )
    assert result.known_pattern is True
    assert result.lane == "registry"
    assert result.task_type == "data.string.normalize_email_list"
    assert result.capability_hint == {
        "task_type": "data.string.normalize_email_list",
        "input_schema_digest": result.capability_hint["input_schema_digest"],
        "output_schema_digest": result.capability_hint["output_schema_digest"],
    }
    assert result.capability_hint["input_schema_digest"]  # present and real
    assert result.duration_ms >= 0.0


def test_classify_task_unknown_routes_to_generative_lane():
    from verge.cascade import classify_task

    result = classify_task(GOLDEN_TASK, known_task_types={"data.other.family"})
    assert result.known_pattern is False
    assert result.lane == "generative"
    assert result.capability_hint is None


def test_classify_task_is_deterministic():
    from verge.cascade import classify_task

    a = classify_task(GOLDEN_TASK, known_task_types={"data.string.normalize_email_list"})
    b = classify_task(GOLDEN_TASK, known_task_types={"data.string.normalize_email_list"})
    assert a.lane == b.lane
    assert a.task_type == b.task_type
    assert a.capability_hint == b.capability_hint


def test_real_pipeline_and_compat_lane_agree():
    """The documented adapter boundary: both lanes must classify identically."""
    from verge.cascade import classify_task

    known = {"data.string.normalize_email_list", "data.other.family"}
    for task in [GOLDEN_TASK]:
        real = classify_task(task, known_task_types=known, use_pipeline=True)
        compat = classify_task(task, known_task_types=known, use_pipeline=False)
        assert real.lane == compat.lane
        assert real.known_pattern == compat.known_pattern
        assert real.task_type == compat.task_type
        assert real.capability_hint == compat.capability_hint


def test_classification_reports_its_decision_source():
    from verge.cascade import classify_task

    real = classify_task(
        GOLDEN_TASK,
        known_task_types={"data.string.normalize_email_list"},
        use_pipeline=True,
    )
    compat = classify_task(
        GOLDEN_TASK,
        known_task_types={"data.string.normalize_email_list"},
        use_pipeline=False,
    )
    assert real.decision_source == "cascade-pipeline@3efd16e"
    assert compat.decision_source == "verge-compat-lane@1"
