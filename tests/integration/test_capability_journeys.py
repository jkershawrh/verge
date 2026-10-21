"""CBT — capability-based testing across the VERGE surface.

Every capability is exercised through its full journey with REAL wired
components (classify → discover → execute → verify → qualify → promote →
reuse → revoke), not just its unit internals. A passing unit test alone
never turns a capability green (docs/acceptance.md).
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.cbt

REPO = Path(__file__).resolve().parents[2]
NOW = "2026-10-21T00:00:00Z"


def _wired(tmp_path, **kw):
    from verge.wiring import build_engine

    return build_engine(root=tmp_path, execution_log=tmp_path / "exec.jsonl", **kw)


def _task(family, input_value, n=1):
    from verge.backends.families import FAMILIES

    fam = FAMILIES[family]
    return {
        "task_id": f"cbt{n:08d}-0000-4000-8000-000000000000",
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
            "test_cases": [{
                "name": "example", "input": fam["example_input"],
                "expected": fam["reference"](fam["example_input"]),
            }],
        },
        "provenance": {"origin": "test", "created_at": NOW},
    }


def _reference(family, input_value):
    from verge.backends.families import FAMILIES

    return FAMILIES[family]["reference"](input_value)


ALL_FAMILIES = [
    "data.string.normalize_email_list",
    "data.list.sort_words",
    "data.string.upper_join",
    "data.number.abs_sum",
    "data.list.reverse_words",
]


@pytest.mark.parametrize("family", ALL_FAMILIES)
def test_capability_journey_full_lifecycle(tmp_path, family):
    """Journey per family: novel → verified → authorized → reused → revoked."""
    wired = _wired(tmp_path)
    example = _reference(family, {"emails": [" A@B.com "]} if "email" in family
                             else ({"values": [-1, 2]} if "abs" in family
                                   else {"words": [" b", "a "]}))

    task = _task(family, json.loads(json.dumps(list(example.values())[0]))
                 if isinstance(example, dict) else example)

    # 1. Novel task: generative lane, 1 LLM call, correct output.
    r1 = wired.engine.submit(task, now=NOW, seed=0)
    assert r1.status == "ok", r1.error
    assert r1.lane == "generative"
    assert r1.llm_calls == 1
    assert r1.created_capability is True
    assert r1.output == _reference(family, task["input"])

    # 2. Reuse: registry lane, zero LLM, same output.
    r2 = wired.engine.submit(task, now=NOW, seed=0)
    assert r2.status == "ok"
    assert r2.lane == "registry"
    assert r2.llm_calls == 0
    assert r2.output == r1.output
    assert r2.capability_id == r1.capability_id

    # 3. Authority: qualified then authorized, ledger-recorded.
    events = [r["event_type"] for r in wired.registry.ledger.iter_records()
              if r["capability_id"] == r1.capability_id]
    assert events == ["qualify", "authorize"]

    # 4. Revocation: capability unusable, generative fallback.
    from verge.hashing import digest_json

    body = {
        "capability_id": r1.capability_id,
        "event_type": "revoke", "from_status": "authorized",
        "to_status": "revoked",
        "evidence": {"evidence_ids": [], "policy_id": "policy:default@1",
                     "satisfied_gates": []},
        "reason": "cbt journey revocation",
        "authority": {"principal": "human:cbt", "method": "human-approval"},
        "recorded_at": NOW,
    }
    wired.registry.update_authority({"record_id": digest_json(body), **body})
    r3 = wired.engine.submit(task, now=NOW, seed=0)
    assert r3.status == "ok"
    assert r3.lane == "generative"
    assert r3.llm_calls == 1


def test_cascade_lanes_agree_across_surface():
    """L2 equivalence journey: real Cascade pipeline vs compat lane on every
    family, both as unknown and as known task types."""
    from verge.cascade import classify_task

    for known in (set(), set(ALL_FAMILIES)):
        for family in ALL_FAMILIES:
            task = _task(family, {"x": 1}, n=2)
            real = classify_task(task, known_task_types=known, use_pipeline=True)
            compat = classify_task(task, known_task_types=known, use_pipeline=False)
            assert real.lane == compat.lane
            assert real.known_pattern == compat.known_pattern


def test_runtime_sandbox_journey(tmp_path):
    """Sandbox journey: unknown ops and structural garbage are rejected as
    execution errors (never exceptions), and the no-eval discipline holds."""
    import inspect

    from verge.runtime import execute_graph

    bad_ops = {
        "ir_version": "1.0.0", "opset_version": "1.0.0",
        "nodes": [{"node_id": "n0", "op": "sys.exit",
                   "inputs": {"value": {"literal": 1}}}],
        "output_binding": {"ref": "$n0"},
    }
    outcome = execute_graph(bad_ops, {})
    assert outcome.status == "error"

    import verge.runtime.opset as opset_mod
    import verge.runtime.interpreter as interp_mod
    for module in (opset_mod, interp_mod):
        source = inspect.getsource(module)
        for banned in ("eval(", "exec(", "__import__", "subprocess", "socket"):
            assert banned not in source, f"{banned} in {module.__name__}"


def test_cross_backend_transfer_journey(tmp_path):
    """Alpha qualifies; beta reuses with zero LLM and no trace access."""
    from verge.backends import make_beta

    wired = _wired(tmp_path)
    task = _task("data.string.upper_join", {"words": ["hello", "verge"]})
    r1 = wired.engine.submit(task, now=NOW, seed=0)
    assert r1.status == "ok" and r1.created_capability

    beta_wired = _wired(tmp_path, backend=make_beta())
    r2 = beta_wired.engine.submit(task, now=NOW, seed=0)
    assert r2.status == "ok"
    assert r2.lane == "registry"
    assert r2.capability_id == r1.capability_id
    assert r2.llm_calls == 0
    assert r2.output == r1.output


def test_sabotaged_backend_journey(tmp_path):
    """Negative journey: a wrong proposal fails verification, nothing is
    admitted, negative evidence is retained on disk."""
    from verge.backends import make_alpha

    class Sabotaged:
        def __init__(self, inner):
            self._inner = inner

        def identity(self):
            return self._inner.identity()

        def reference(self, tt, inp):
            return self._inner.reference(tt, inp)

        def solve(self, task, *, seed=0, now=None):
            trace = self._inner.solve(task, seed=seed, now=now)
            for step in trace["steps"]:
                if step.get("config", {}).get("op") == "number.abs":
                    step["config"]["op"] = "core.identity"
            return trace

    wired = _wired(tmp_path, backend=Sabotaged(make_alpha()))
    task = _task("data.number.abs_sum", {"values": [-1, 2, -3]})
    result = wired.engine.submit(task, now=NOW, seed=0)
    assert result.status == "error"
    assert "verification" in (result.error or "").lower()
    assert list((tmp_path / "capabilities").glob("*.json")) == []
    assert list((tmp_path / "evidence").glob("*.json"))
