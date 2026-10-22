"""TDD — CascadeMemoryOracle: Cascade's memory as VERGE's verification oracle.

Red-first. This is the Phase 3 innovation that eliminates manual oracle
authorship: instead of domain experts writing test cases, Cascade's
accumulated memory (what it has classified, suppressed, and escalated)
becomes the correctness reference for VERGE's verification pipeline.

The oracle queries Cascade's recall engine for signals similar to the
task input, retrieves their historical outcomes, and uses consensus as
the expected output. Proposals that produce outputs matching the
historical consensus are verified; those that deviate are rejected.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

NOW = "2026-10-21T00:00:00Z"


class FakeCascadeMemory:
    """Test double for Cascade's recall engine (POST /recall)."""

    def __init__(self, memories: list[dict] | None = None):
        self._memories = memories or []

    def recall(self, signal: dict, limit: int = 10) -> list[dict]:
        """Return memories similar to the signal, scored by relevance."""
        scored = []
        for mem in self._memories:
            score = self._similarity(signal, mem)
            if score > 0:
                scored.append((score, mem))
        scored.sort(key=lambda x: -x[0])
        return [mem for _, mem in scored[:limit]]

    def _similarity(self, signal: dict, memory: dict) -> float:
        if signal.get("signal_type") != memory.get("signal_type"):
            return 0.0
        if signal.get("severity") == memory.get("severity"):
            return 1.0
        return 0.5


MEMORIES = [
    {"signal_type": "event_unhealthy", "severity": "medium",
     "content": {"pod": "api-7f8b9", "namespace": "prod"},
     "outcome": {"classification": "needs_attention", "confidence": 0.9}},
    {"signal_type": "event_unhealthy", "severity": "medium",
     "content": {"pod": "worker-2c4d", "namespace": "prod"},
     "outcome": {"classification": "needs_attention", "confidence": 0.85}},
    {"signal_type": "event_unhealthy", "severity": "low",
     "content": {"pod": "sidecar-1a", "namespace": "dev"},
     "outcome": {"classification": "routine_noise", "confidence": 0.95}},
    {"signal_type": "event_logging", "severity": "info",
     "content": {"message": "connection pool exhausted"},
     "outcome": {"classification": "routine_noise", "confidence": 0.99}},
]


def test_oracle_returns_expected_output_from_similar_memories():
    from verge.oracle import CascadeMemoryOracle

    oracle = CascadeMemoryOracle(cascade=FakeCascadeMemory(MEMORIES))
    signal = {"signal_type": "event_unhealthy", "severity": "medium",
              "content": {"pod": "api-new", "namespace": "prod"}}
    expected = oracle.expected_output(signal)
    # Two similar memories both say "needs_attention" → consensus
    assert expected is not None
    assert expected["classification"] == "needs_attention"


def test_oracle_returns_none_for_novel_signals():
    from verge.oracle import CascadeMemoryOracle

    oracle = CascadeMemoryOracle(cascade=FakeCascadeMemory(MEMORIES))
    signal = {"signal_type": "completely_new_type", "severity": "critical",
              "content": {}}
    expected = oracle.expected_output(signal)
    assert expected is None  # no similar memories → can't verify


def test_oracle_verifies_matching_output():
    from verge.oracle import CascadeMemoryOracle

    oracle = CascadeMemoryOracle(cascade=FakeCascadeMemory(MEMORIES))
    signal = {"signal_type": "event_unhealthy", "severity": "medium",
              "content": {"pod": "api-new"}}
    result = oracle.verify(
        signal=signal,
        actual_output={"classification": "needs_attention", "confidence": 0.88},
    )
    assert result["verified"] is True
    assert result["basis"] == "cascade_memory_consensus"
    assert result["similar_count"] >= 2


def test_oracle_rejects_deviant_output():
    from verge.oracle import CascadeMemoryOracle

    oracle = CascadeMemoryOracle(cascade=FakeCascadeMemory(MEMORIES))
    signal = {"signal_type": "event_unhealthy", "severity": "medium",
              "content": {"pod": "api-new"}}
    result = oracle.verify(
        signal=signal,
        actual_output={"classification": "routine_noise", "confidence": 0.5},
    )
    assert result["verified"] is False
    assert "deviation" in result["reason"].lower()


def test_oracle_records_provenance():
    from verge.oracle import CascadeMemoryOracle

    oracle = CascadeMemoryOracle(cascade=FakeCascadeMemory(MEMORIES))
    signal = {"signal_type": "event_unhealthy", "severity": "medium",
              "content": {}}
    result = oracle.verify(
        signal=signal,
        actual_output={"classification": "needs_attention"},
    )
    assert result["oracle_type"] == "cascade_memory"
    assert result["memory_digest"]  # provenance of what was consulted


def test_oracle_with_no_memory_returns_cannot_verify():
    from verge.oracle import CascadeMemoryOracle

    oracle = CascadeMemoryOracle(cascade=FakeCascadeMemory([]))
    result = oracle.verify(
        signal={"signal_type": "anything", "severity": "info", "content": {}},
        actual_output={"classification": "test"},
    )
    assert result["verified"] is False
    assert "no similar" in result["reason"].lower()


def test_oracle_consensus_threshold():
    """When similar memories disagree, the oracle requires a supermajority."""
    from verge.oracle import CascadeMemoryOracle

    mixed = [
        {"signal_type": "event_x", "severity": "medium", "content": {},
         "outcome": {"classification": "needs_attention"}},
        {"signal_type": "event_x", "severity": "medium", "content": {},
         "outcome": {"classification": "needs_attention"}},
        {"signal_type": "event_x", "severity": "medium", "content": {},
         "outcome": {"classification": "routine_noise"}},  # dissenter
    ]
    oracle = CascadeMemoryOracle(
        cascade=FakeCascadeMemory(mixed), consensus_threshold=0.6
    )
    signal = {"signal_type": "event_x", "severity": "medium", "content": {}}
    result = oracle.verify(
        signal=signal,
        actual_output={"classification": "needs_attention"},
    )
    # 2/3 agree → above threshold → verified
    assert result["verified"] is True


def test_oracle_low_consensus_rejects():
    """When memories are split, the oracle can't verify."""
    from verge.oracle import CascadeMemoryOracle

    split = [
        {"signal_type": "event_y", "severity": "medium", "content": {},
         "outcome": {"classification": "A"}},
        {"signal_type": "event_y", "severity": "medium", "content": {},
         "outcome": {"classification": "B"}},
    ]
    oracle = CascadeMemoryOracle(
        cascade=FakeCascadeMemory(split), consensus_threshold=0.7
    )
    signal = {"signal_type": "event_y", "severity": "medium", "content": {}}
    result = oracle.verify(
        signal=signal,
        actual_output={"classification": "A"},
    )
    # 50% consensus < 70% threshold → cannot verify
    assert result["verified"] is False
    assert "consensus" in result["reason"].lower()
