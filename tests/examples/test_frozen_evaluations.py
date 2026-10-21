"""EDD — frozen evaluation cases against the REAL wired engine.

Outcomes, baselines, cases and thresholds were frozen BEFORE this suite ran
(docs/acceptance.md): the datasets live in experiments/*/dataset.jsonl with
digests recorded in their manifests (commit history proves the freeze
preceded the first green run here).

Thresholds (frozen):
- first-pass correctness on declared cases: 100%
- second-pass (registry) correctness: 100%, with 0 LLM calls
- held-out correctness (e5 heldout split, seed 9999): >= 5/6 cases per family
- cost per verified task: > 0 and computable for every task
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.edd

REPO = Path(__file__).resolve().parents[2]
NOW = "2026-10-21T00:00:00Z"
HELDOUT = REPO / "experiments" / "e5-cumulative" / "heldout.jsonl"


def _load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def _engine(tmp_path):
    from verge.wiring import build_engine

    wired = build_engine(root=tmp_path, execution_log=tmp_path / "exec.jsonl")
    return wired


def _task_for(case: dict) -> dict:
    from verge.backends.families import FAMILIES

    fam = FAMILIES[case["task_type"]]
    return {
        "task_id": f"edd-{abs(hash(case['case_id'])) % 10**12:012d}-0000-4000-8000-000000000000",
        "task_type": case["task_type"],
        "contract_version": "1.0.0",
        "input": case["input"],
        "input_schema": fam["input_schema"],
        "output_schema": fam["output_schema"],
        "acceptance": {
            "properties": [{
                "description": "output matches family reference semantics",
                "kind": "differential", "expression": None,
            }],
            "test_cases": [{
                "name": "declared", "input": case["input"],
                "expected": case["expected"],
            }],
        },
        "provenance": {"origin": "experiment", "created_at": NOW},
    }


@pytest.fixture()
def wired(tmp_path):
    return _engine(tmp_path)


def test_frozen_e2_first_and_second_pass(wired):
    """Frozen outcome: every declared e2 case passes on first submission
    and again on resubmission. The FIRST case of each family is generative
    (1 LLM call, creates the capability); every subsequent case of the same
    family is served from the registry (0 LLM calls) — the accumulation
    hypothesis, measured on frozen data."""
    cases = _load(REPO / "experiments" / "e2-selfcompile" / "dataset.jsonl")
    assert len(cases) == 40  # frozen dataset size
    seen_families: set[str] = set()
    for case in cases:
        task = _task_for(case)
        r1 = wired.engine.submit(task, now=NOW, seed=0)
        assert r1.status == "ok", f"{case['case_id']}: {r1.error}"
        assert r1.output == case["expected"], case["case_id"]
        if case["task_type"] not in seen_families:
            assert r1.llm_calls == 1, case["case_id"]
            assert r1.created_capability is True, case["case_id"]
            seen_families.add(case["task_type"])
        else:
            assert r1.llm_calls == 0, case["case_id"]
            assert r1.lane == "registry", case["case_id"]
        r2 = wired.engine.submit(task, now=NOW, seed=0)
        assert r2.status == "ok", case["case_id"]
        assert r2.output == case["expected"], case["case_id"]
        assert r2.llm_calls == 0, case["case_id"]
        assert r2.lane == "registry", case["case_id"]


def test_frozen_heldout_correctness_threshold(wired):
    """Frozen threshold: >= 5/6 held-out cases per family complete correctly
    through the warmed registry with zero LLM calls."""
    assert HELDOUT.exists(), "held-out dataset missing"
    heldout = _load(HELDOUT)
    # Warm the registry on the evolution split first (frozen e5 dataset).
    warm = _load(REPO / "experiments" / "e5-cumulative" / "dataset.jsonl")
    for case in warm:
        wired.engine.submit(_task_for(case), now=NOW, seed=0)

    per_family: dict[str, list[bool]] = {}
    for case in heldout:
        result = wired.engine.submit(_task_for(case), now=NOW, seed=0)
        ok = (
            result.status == "ok"
            and result.output == case["expected"]
            and result.llm_calls == 0
        )
        per_family.setdefault(case["task_type"], []).append(ok)

    for family, outcomes in per_family.items():
        passed = sum(outcomes)
        assert passed >= 5, f"{family}: only {passed}/{len(outcomes)} held-out correct"


def test_frozen_cost_per_verified_task(wired):
    cases = _load(REPO / "experiments" / "e2-selfcompile" / "dataset.jsonl")[:10]
    for case in cases:
        wired.engine.submit(_task_for(case), now=NOW, seed=0)
    cpvt = wired.engine.cost_ledger.cost_per_verified_task()
    assert cpvt["verified_tasks"] == 10
    assert cpvt["cost_ms_per_verified_task"] > 0
    # Frozen decomposition: every phase must be priced.
    components = {
        e["component"] for e in wired.engine.cost_ledger.snapshot()
    }
    assert {"classify", "llm_solve", "compile", "verify", "execute"} <= components
