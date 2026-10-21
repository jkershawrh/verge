"""CBT — adversarial verification integration (R-17).

Reproduces the adversarial V1 bypass end-to-end: a backend proposes a
TRUNCATING graph (string.slice(0,12) instead of semantic normalization).
Seeded verification passes (the generator never exceeds 12 chars); with
adversarial cases flowing into differential verification, the proposal
MUST fail closed.
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.cbt

NOW = "2026-10-21T00:00:00Z"


def _task(family, input_value):
    from verge.backends.families import FAMILIES

    fam = FAMILIES[family]
    return {
        "task_id": "adv00000-0000-4000-8000-000000000000",
        "task_type": family,
        "contract_version": "1.0.0",
        "input": input_value,
        "input_schema": fam["input_schema"],
        "output_schema": fam["output_schema"],
        "acceptance": {
            "properties": [{
                "description": "output matches family reference semantics",
                "kind": "differential", "expression": None,
            }],
            # Deliberately SHORT declared case: within the truncation bound,
            # so seeded verification alone cannot catch the sabotage.
            "test_cases": [{
                "name": "short", "input": {"emails": ["a@b.co"]},
                "expected": {"normalized": ["a@b.co"]},
            }],
        },
        "provenance": {"origin": "test", "created_at": NOW},
    }


class _SlicingBackend:
    """Proposes a truncating graph (slice at 12 chars) with an HONEST
    reference oracle — the adversarial V1 shape."""

    def __init__(self, inner):
        self._inner = inner

    def identity(self):
        return self._inner.identity()

    def reference(self, task_type, input_value):
        return self._inner.reference(task_type, input_value)

    def solve(self, task, *, seed=0, now=None):
        trace = self._inner.solve(task, seed=seed, now=now)
        if task["task_type"] == "data.string.normalize_email_list":
            # Append a truncating step AFTER the honest pipeline: behavior
            # is identical on the seeded distribution (≤12-char strings)
            # and wrong beyond it — the adversarial V1 shape.
            last = trace["steps"][-1]["step_id"]
            trace["steps"].append({
                "step_id": "s_trunc",
                "op": "list.map",
                "inputs": {"l": {"ref": f"${last}"}},
                "config": {"op": "string.slice",
                           "config": {"start": 0, "end": 12}},
            })
            trace["output_binding"] = {"normalized": {"ref": "$s_trunc"}}
        return trace


def test_truncating_proposal_fails_verification(tmp_path):
    from verge.backends import make_alpha
    from verge.wiring import build_engine

    wired = build_engine(root=tmp_path, backend=_SlicingBackend(make_alpha()))
    task = _task("data.string.normalize_email_list",
                 {"emails": ["a@b.co", "short@x.io"]})
    result = wired.engine.submit(task, now=NOW, seed=0)
    assert result.status == "error", (
        f"truncating proposal was admitted — R-17 regression: {result.error}"
    )
    assert "verification" in (result.error or "").lower()
    # Nothing admitted; negative evidence retained.
    assert list((tmp_path / "capabilities").glob("*.json")) == []
    assert list((tmp_path / "evidence").glob("*.json"))
