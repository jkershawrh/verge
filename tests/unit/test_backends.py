"""TDD — L4 simulated backends.

Red-first: written before verge.backends existed.

Honesty model (D-003): simulated backends are deterministic test doubles
labeled model.kind="simulated" in every trace. They demonstrate mechanism
(canonical agreement, verification, cross-model reuse), NOT independence
between real foundation models. Token counts are a visible estimate model:
tokens_in = 180 + len(canonical_json(task))//4, tokens_out =
len(canonical_json(steps+binding))//4.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
GOLDEN_TASK = json.loads(
    (REPO / "contracts" / "examples" / "task.valid.json").read_text()
)


def _task(task_type, input_value, input_schema, output_schema):
    return {
        "task_id": "11111111-2222-3333-4444-555555555555",
        "task_type": task_type,
        "contract_version": "1.0.0",
        "input": input_value,
        "input_schema": input_schema,
        "output_schema": output_schema,
        "acceptance": {"properties": [], "test_cases": []},
        "provenance": {"origin": "test", "created_at": "2026-10-21T00:00:00Z"},
    }


SORT_TASK = _task(
    "data.list.sort_words",
    {"words": ["  banana", "apple", " cherry "]},
    {"type": "object", "properties": {"words": {"type": "array", "items": {"type": "string"}}}},
    {"type": "object", "properties": {"sorted": {"type": "array", "items": {"type": "string"}}}},
)


def test_backend_identity_is_labeled_simulated():
    from verge.backends import make_alpha

    backend = make_alpha()
    ident = backend.identity()
    assert ident["kind"] == "simulated"
    assert ident["identity"].startswith("simulated:")


def test_solve_returns_trace_conforming_to_contract():
    from verge.backends import make_alpha
    from verge.contracts import validate

    trace = make_alpha().solve(GOLDEN_TASK, seed=0, now="2026-10-21T00:00:00Z")
    validate(trace, "verge.trace")


def test_solve_is_deterministic_for_fixed_seed():
    from verge.backends import make_alpha

    a = make_alpha().solve(GOLDEN_TASK, seed=0, now="2026-10-21T00:00:00Z")
    b = make_alpha().solve(GOLDEN_TASK, seed=0, now="2026-10-21T00:00:00Z")
    assert a["trace_id"] == b["trace_id"]
    assert a["steps"] == b["steps"]
    assert a["output_binding"] == b["output_binding"]


def test_trace_records_model_identity_and_cost():
    from verge.backends import make_alpha

    trace = make_alpha().solve(GOLDEN_TASK, seed=0, now="2026-10-21T00:00:00Z")
    assert trace["model"]["identity"] == make_alpha().identity()["identity"]
    assert trace["cost"]["llm_calls"] == 1
    assert trace["cost"]["llm_tokens_in"] > 0
    assert trace["cost"]["llm_tokens_out"] > 0


def test_token_estimate_follows_documented_model():
    from verge.backends import make_alpha
    from verge.hashing import canonical_json

    trace = make_alpha().solve(GOLDEN_TASK, seed=0, now="2026-10-21T00:00:00Z")
    expected_in = 180 + len(canonical_json(GOLDEN_TASK)) // 4
    assert trace["cost"]["llm_tokens_in"] == expected_in


def test_alpha_normalize_strategy_trims_then_lowers():
    from verge.backends import make_alpha

    trace = make_alpha().solve(GOLDEN_TASK, seed=0, now="2026-10-21T00:00:00Z")
    ops = [(s["op"], s.get("config", {}).get("op")) for s in trace["steps"]]
    assert ("list.map", "string.trim") in ops
    assert ("list.map", "string.to_lower") in ops
    assert ops.index(("list.map", "string.trim")) < ops.index(("list.map", "string.to_lower"))


def test_beta_normalize_strategy_lowers_then_trims():
    from verge.backends import make_beta

    trace = make_beta().solve(GOLDEN_TASK, seed=0, now="2026-10-21T00:00:00Z")
    ops = [(s["op"], s.get("config", {}).get("op")) for s in trace["steps"]]
    assert ("list.map", "string.to_lower") in ops
    assert ("list.map", "string.trim") in ops
    assert ops.index(("list.map", "string.to_lower")) < ops.index(("list.map", "string.trim"))


def test_alpha_and_beta_produce_structurally_different_traces():
    from verge.backends import make_alpha, make_beta

    a = make_alpha().solve(GOLDEN_TASK, seed=0, now="2026-10-21T00:00:00Z")
    b = make_beta().solve(GOLDEN_TASK, seed=0, now="2026-10-21T00:00:00Z")
    assert a["steps"] != b["steps"]


def test_reference_semantics_available_for_differential():
    from verge.backends import make_alpha

    backend = make_alpha()
    assert callable(backend.reference)
    out = backend.reference(
        "data.string.normalize_email_list",
        {"emails": ["  Alice@Example.COM ", "bob@example.com"]},
    )
    assert out == {"normalized": ["alice@example.com", "bob@example.com"]}


def test_unknown_family_raises_clearly():
    from verge.backends import make_alpha

    alien = dict(GOLDEN_TASK, task_type="data.alien.family")
    with pytest.raises(NotImplementedError):
        make_alpha().solve(alien, seed=0, now="2026-10-21T00:00:00Z")


def test_both_backends_cover_all_five_mvp_families():
    from verge.backends import FAMILIES, make_alpha, make_beta

    assert len(FAMILIES) == 5
    for backend in (make_alpha(), make_beta()):
        for family in FAMILIES:
            task = _task(family, FAMILIES[family]["example_input"],
                         FAMILIES[family]["input_schema"],
                         FAMILIES[family]["output_schema"])
            trace = backend.solve(task, seed=0, now="2026-10-21T00:00:00Z")
            assert trace["steps"], f"{backend.identity()} has no strategy for {family}"
