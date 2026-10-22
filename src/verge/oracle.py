"""CascadeMemoryOracle — Cascade's accumulated memory as VERGE's verification oracle.

THE KEY INNOVATION (Phase 3 of the product roadmap): eliminates manual oracle
authorship. Instead of domain experts writing test cases, Cascade's memory
(what it has classified, suppressed, and escalated over months of operation)
becomes the correctness reference for VERGE's verification pipeline.

How it works:
1. A signal arrives that needs a capability (enrichment, routing, transform)
2. The oracle queries Cascade's recall engine for similar signals
3. Similar signals' historical outcomes form a consensus
4. If the LLM's proposal produces output matching the consensus → verified
5. If it deviates → rejected (the proposal would produce abnormal results
   for inputs Cascade has already learned are normal)

This means: deploy the system, replay historical data through Kafka into
Cascade, and the oracle is ready. No human writes test cases.

Honesty: this oracle is only as good as Cascade's memory. If Cascade's rules
are wrong, the oracle is wrong. Shadow validation (Cascade's 5% re-check)
catches rule errors. The consensus threshold provides a confidence bound.
For novel signals (no similar memories), the oracle returns "cannot verify"
and the system falls back to cross-proposer consensus (E12 pattern).
"""

from __future__ import annotations

from typing import Any, Protocol


class CascadeRecall(Protocol):
    """The interface Cascade's recall engine must provide."""

    def recall(self, signal: dict, limit: int = 10) -> list[dict]:
        """Return similar memories, scored by relevance."""
        ...


class CascadeMemoryOracle:
    """Uses Cascade's memory as a verification oracle for VERGE.

    The oracle queries Cascade's recall engine for signals similar to the
    task input, retrieves their historical outcomes, and uses consensus
    as the expected output.
    """

    def __init__(
        self,
        *,
        cascade: CascadeRecall,
        recall_limit: int = 10,
        consensus_threshold: float = 0.6,
        min_similar: int = 2,
    ):
        self._cascade = cascade
        self._recall_limit = recall_limit
        self._consensus_threshold = consensus_threshold
        self._min_similar = min_similar

    def expected_output(self, signal: dict) -> dict | None:
        """The consensus outcome of similar signals in Cascade's memory.

        Returns None when there aren't enough similar memories to form
        a consensus (novel signal — cannot verify)."""
        similar = self._cascade.recall(signal, limit=self._recall_limit)
        if len(similar) < self._min_similar:
            return None

        # Group outcomes by their classification to find the consensus
        votes: dict[str, list[dict]] = {}
        for mem in similar:
            outcome = mem.get("outcome", {})
            key = outcome.get("classification", "unknown")
            votes.setdefault(key, []).append(outcome)

        # Find the majority classification
        best_key = max(votes, key=lambda k: len(votes[k]))
        vote_ratio = len(votes[best_key]) / len(similar)
        if vote_ratio < self._consensus_threshold:
            return None  # memories disagree → no reliable consensus

        # Build the consensus outcome from the winning votes
        winner = votes[best_key]
        consensus: dict[str, Any] = {"classification": best_key}
        if winner:
            avg_confidence = sum(
                w.get("confidence", 0.5) for w in winner
            ) / len(winner)
            consensus["confidence"] = round(avg_confidence, 3)
        return consensus

    def verify(
        self,
        *,
        signal: dict,
        actual_output: dict,
    ) -> dict:
        """Verify an actual output against Cascade's memory consensus.

        Returns a verification result dict:
        - verified: bool
        - reason: str (why it passed or failed)
        - basis: str (what was consulted)
        - similar_count: int (how many memories were found)
        - oracle_type: str
        - memory_digest: str (provenance of what was consulted)
        """
        from verge.hashing import digest_json

        similar = self._cascade.recall(signal, limit=self._recall_limit)
        memory_digest = digest_json(similar) if similar else ""

        if len(similar) < self._min_similar:
            return {
                "verified": False,
                "reason": f"no similar memories (found {len(similar)}, "
                          f"need {self._min_similar}); cannot verify novel signal",
                "basis": "cascade_memory_insufficient",
                "similar_count": len(similar),
                "oracle_type": "cascade_memory",
                "memory_digest": memory_digest,
            }

        expected = self.expected_output(signal)
        if expected is None:
            return {
                "verified": False,
                "reason": "memories disagree; consensus below threshold; "
                          "cannot form reliable expectation",
                "basis": "cascade_memory_no_consensus",
                "similar_count": len(similar),
                "oracle_type": "cascade_memory",
                "memory_digest": memory_digest,
            }

        # Compare the actual output's classification against the consensus
        actual_class = actual_output.get("classification", "")
        expected_class = expected.get("classification", "")
        if actual_class == expected_class:
            return {
                "verified": True,
                "reason": f"output classification '{actual_class}' matches "
                          f"cascade memory consensus from {len(similar)} "
                          f"similar signals",
                "basis": "cascade_memory_consensus",
                "similar_count": len(similar),
                "oracle_type": "cascade_memory",
                "memory_digest": memory_digest,
                "expected": expected,
            }

        return {
            "verified": False,
            "reason": f"output deviation: proposal produces "
                      f"'{actual_class}' but cascade memory consensus "
                      f"says '{expected_class}' for similar signals",
            "basis": "cascade_memory_deviation",
            "similar_count": len(similar),
            "oracle_type": "cascade_memory",
            "memory_digest": memory_digest,
            "expected": expected,
        }


class HttpCascadeRecall:
    """Cascade recall engine client (POST /recall on the Cascade service)."""

    def __init__(self, base_url: str = "http://localhost:8090"):
        self._base_url = base_url.rstrip("/")

    def recall(self, signal: dict, limit: int = 10) -> list[dict]:
        """Query Cascade's recall engine.

        Wire contract verified against cascade_compression.service: POST
        /recall takes a FLAT SignalInput body (signal_type, severity,
        source, cluster, namespace, content, labels — all defaulted) and
        returns {"matches": [...], "query_ms": float}. There is no
        server-side limit parameter; the limit is applied client-side.
        """
        import json
        import urllib.request

        request = urllib.request.Request(
            f"{self._base_url}/recall",
            data=json.dumps(signal).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            data = json.loads(response.read().decode())
        matches = data.get("matches", [])
        return matches[:limit] if limit else matches
