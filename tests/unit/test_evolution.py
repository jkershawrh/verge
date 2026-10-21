"""TDD — recursive graph evolution (verge.evolution).

Red-first discipline: every test here was observed failing before the
``verge.evolution`` package existed. Package imports are function-local so
the red run reports per-test failures instead of one collection error.
"""

import pytest

pytestmark = pytest.mark.unit

from verge.hashing import digest_json
from verge.ir import graph_digest, validate_graph
from verge.runtime import execute_graph
from verge.runtime.opset import OPSET_VERSION

NOW = "2026-10-21T00:00:00Z"


def _signatures():
    from verge.runtime import list_ops, op_signature

    return {op: op_signature(op) for op in list_ops()}


def _family_graph(task_type: str, input_value: dict) -> dict:
    """The graph the real alpha backend + compiler produce for a task."""
    from verge.backends.families import FAMILIES
    from verge.backends.simulated import make_alpha
    from verge.compiler import compile_trace

    fam = FAMILIES[task_type]
    task = {
        "task_id": "e4-unit-0000-0000-0000-000000000000",
        "task_type": task_type,
        "contract_version": "1.0.0",
        "input": input_value,
        "input_schema": fam["input_schema"],
        "output_schema": fam["output_schema"],
        "acceptance": {
            "properties": [
                {
                    "description": "matches family reference",
                    "kind": "differential",
                    "expression": None,
                }
            ],
            "test_cases": [],
        },
        "provenance": {"origin": "test", "created_at": NOW},
    }
    trace = make_alpha().solve(task, seed=0, now=NOW)
    return compile_trace(trace, opset_signatures=_signatures())


def _email_graph() -> dict:
    return _family_graph(
        "data.string.normalize_email_list",
        {"emails": ["  Alice@Example.COM ", "bob@test.io"]},
    )


def _outputs(graph: dict, inputs: list) -> list:
    outs = []
    for value in inputs:
        outcome = execute_graph(graph, value)
        assert outcome.status == "ok", outcome.error
        outs.append(outcome.output)
    return outs


_EMAIL_INPUTS = [
    {"emails": ["  Alice@Example.COM ", "bob@test.io"]},
    {"emails": ["MIXED@Case.IO", "  spaced@dev.org\t"]},
    {"emails": []},
]


# --- rewrite generation --------------------------------------------------------


def test_fusion_of_email_graph_is_valid_and_equivalent():
    from verge.evolution import rewrite_graph

    graph = _email_graph()
    candidates = rewrite_graph(graph)
    fused = [c for c in candidates if _map_node_count(c) == 1]
    assert fused, "expected a single-node fused candidate"
    candidate = fused[0]
    # structure: valid against the graph contract + IR validation
    assert validate_graph(candidate) == []
    # pin: fusion uses the chained config, so the graph must declare 1.1.0
    assert candidate["opset_version"] == "1.1.0"
    # behavior: identical outputs on family examples
    assert _outputs(candidate, _EMAIL_INPUTS) == _outputs(graph, _EMAIL_INPUTS)
    # the fused node carries the chain, order preserved (trim then to_lower)
    maps = [n for n in candidate["nodes"] if n["op"] == "list.map"]
    assert len(maps) == 1
    assert maps[0]["config"] == {"ops": ["string.trim", "string.to_lower"]}


def test_fusion_of_three_map_chain_collapses_to_one_node():
    from verge.evolution import rewrite_graph

    graph = {
        "ir_version": "1.0.0",
        "opset_version": "1.0.0",
        "nodes": [
            {
                "node_id": "m1",
                "op": "list.map",
                "inputs": {"l": {"ref": "input"}},
                "config": {"op": "string.trim"},
            },
            {
                "node_id": "m2",
                "op": "list.map",
                "inputs": {"l": {"ref": "$m1"}},
                "config": {"op": "string.to_lower"},
            },
            {
                "node_id": "m3",
                "op": "list.map",
                "inputs": {"l": {"ref": "$m2"}},
                "config": {"op": "string.to_upper"},
            },
        ],
        "output_binding": {"ref": "$m3"},
    }
    candidates = rewrite_graph(graph)
    fused = [c for c in candidates if _map_node_count(c) == 1]
    assert fused
    candidate = fused[0]
    maps = [n for n in candidate["nodes"] if n["op"] == "list.map"]
    assert maps[0]["config"] == {
        "ops": ["string.trim", "string.to_lower", "string.to_upper"]
    }
    inputs = [["  MiXeD ", " b  "]]
    assert _outputs(candidate, inputs) == _outputs(graph, inputs)
    assert validate_graph(candidate) == []


def _map_node_count(graph: dict) -> int:
    return sum(1 for n in graph["nodes"] if n["op"] == "list.map")


def test_non_fusable_structures_left_alone():
    from verge.evolution import rewrite_graph

    # map -> sort: the consumer is not a map, nothing to fuse or swap
    graph = {
        "ir_version": "1.0.0",
        "opset_version": "1.0.0",
        "nodes": [
            {
                "node_id": "m1",
                "op": "list.map",
                "inputs": {"l": {"ref": "input"}},
                "config": {"op": "string.trim"},
            },
            {
                "node_id": "s1",
                "op": "list.sort",
                "inputs": {"l": {"ref": "$m1"}},
            },
        ],
        "output_binding": {"ref": "$s1"},
    }
    assert rewrite_graph(graph) == []

    # producer referenced twice (output binding keeps it alive): no fusion
    graph2 = {
        "ir_version": "1.0.0",
        "opset_version": "1.0.0",
        "nodes": [
            {
                "node_id": "m1",
                "op": "list.map",
                "inputs": {"l": {"ref": "input"}},
                "config": {"op": "string.trim"},
            },
            {
                "node_id": "m2",
                "op": "list.map",
                "inputs": {"l": {"ref": "$m1"}},
                "config": {"op": "string.to_lower"},
            },
        ],
        "output_binding": {
            "trimmed": {"ref": "$m1"},
            "both": {"ref": "$m2"},
        },
    }
    candidates = rewrite_graph(graph2)
    assert all(_map_node_count(c) == 2 for c in candidates), (
        "producer referenced elsewhere must never be fused away"
    )


def test_commutative_swap_changes_digest_not_behavior():
    from verge.evolution import rewrite_graph

    graph = _email_graph()
    candidates = rewrite_graph(graph)
    swaps = [
        c
        for c in candidates
        if _map_node_count(c) == 2
        and _map_configs(c) == [{"op": "string.to_lower"}, {"op": "string.trim"}]
    ]
    assert swaps, "expected a swapped-order candidate for trim/to_lower"
    swapped = swaps[0]
    # different structural identity, same behavior, honest pin (no new features)
    assert graph_digest(swapped) != graph_digest(graph)
    assert swapped["opset_version"] == "1.2.0"  # current runtime default
    assert _outputs(swapped, _EMAIL_INPUTS) == _outputs(graph, _EMAIL_INPUTS)


def _map_configs(graph: dict) -> list[dict]:
    return [n.get("config", {}) for n in graph["nodes"] if n["op"] == "list.map"]


def test_rewrite_report_records_dropped_candidates_with_reasons():
    from verge.evolution import rewrite_graph_report

    graph = _email_graph()
    report = rewrite_graph_report(graph)
    assert set(report) == {"candidates", "dropped"}
    rules = {c["rule"] for c in report["candidates"]}
    assert rules == {"map-chain-fusion", "commutative-map-swap"}
    for cand in report["candidates"]:
        assert cand["digest"] == graph_digest(cand["graph"])
        assert validate_graph(cand["graph"]) == []
    # determinism: same input, same candidate digests, same order
    again = rewrite_graph_report(graph)
    assert [c["digest"] for c in again["candidates"]] == (
        [c["digest"] for c in report["candidates"]]
    )


def test_invalid_chain_candidates_fail_validation():
    from verge.evolution.rewrite import validate_candidate

    def graph_with_map_config(config, opset_version="1.1.0"):
        return {
            "ir_version": "1.0.0",
            "opset_version": opset_version,
            "nodes": [
                {
                    "node_id": "m",
                    "op": "list.map",
                    "inputs": {"l": {"ref": "input"}},
                    "config": config,
                }
            ],
            "output_binding": {"ref": "$m"},
        }

    # unknown op inside the chain
    assert validate_candidate(graph_with_map_config({"ops": ["core.nonexistent"]}))
    # malformed entry form
    assert validate_candidate(graph_with_map_config({"ops": [{"op": 5}]}))
    # chained config on list.filter is not a valid graph
    bad_filter = {
        "ir_version": "1.0.0",
        "opset_version": "1.1.0",
        "nodes": [
            {
                "node_id": "f",
                "op": "list.filter",
                "inputs": {"l": {"ref": "input"}},
                "config": {"ops": ["compare.gt"]},
            }
        ],
        "output_binding": {"ref": "$f"},
    }
    assert validate_candidate(bad_filter)


# --- benchmark ------------------------------------------------------------------


def _slow_and_fast_graphs():
    ops_slow = {"ops": ["string.trim"] * 6}
    slow = {
        "ir_version": "1.0.0",
        "opset_version": "1.1.0",
        "nodes": [
            {
                "node_id": "m",
                "op": "list.map",
                "inputs": {"l": {"ref": "input.words"}},
                "config": ops_slow,
            }
        ],
        "output_binding": {"ref": "$m"},
    }
    fast = {
        "ir_version": "1.0.0",
        "opset_version": "1.0.0",
        "nodes": [
            {
                "node_id": "m",
                "op": "list.map",
                "inputs": {"l": {"ref": "input.words"}},
                "config": {"op": "string.trim"},
            }
        ],
        "output_binding": {"ref": "$m"},
    }
    return slow, fast


def _big_budget_executor(graph, input_value):
    """Executor with raised evaluation budget: the 6-op chains over 3000
    elements exceed the wiring default (10k applications) by design."""
    from verge.runtime import ExecutionLimits

    return execute_graph(
        graph, input_value, ExecutionLimits(max_node_evaluations=200_000)
    )


def test_benchmark_reports_sane_numbers():
    from verge.evolution import benchmark

    slow, _fast = _slow_and_fast_graphs()
    cases = [{"input": {"words": ["  a ", "b"] * 1500}} for _ in range(2)]
    result = benchmark(slow, cases, _big_budget_executor, repeats=3)
    assert result["ok"] is True
    assert result["n_cases"] == 2
    assert result["repeats"] == 3
    assert result["n_samples"] == 6
    assert result["median_ms"] > 0
    assert result["p95_ms"] >= result["median_ms"]
    # 1 node application + 3000 elements x 6 chained ops, per case
    assert result["node_evaluations"] == 2 * (1 + 3000 * 6)


def test_benchmark_records_failures():
    from verge.evolution import benchmark

    broken = {
        "ir_version": "1.0.0",
        "opset_version": "1.0.0",
        "nodes": [
            {
                "node_id": "m",
                "op": "list.map",
                "inputs": {"l": {"ref": "input.words"}},
                "config": {"op": "string.trim"},
            }
        ],
        "output_binding": {"ref": "$m"},
    }
    result = benchmark(broken, [{"input": {"words": [1, 2]}}], execute_graph, repeats=1)
    assert result["ok"] is False
    assert result["error"]
    assert result["n_samples"] == 0


# --- selector --------------------------------------------------------------------


def _manifest(cid, graph_ref):
    return {
        "capability_id": cid,
        "implementation": {"graph_ref": graph_ref},
    }


def test_selector_picks_the_faster_graph():
    from verge.evolution import benchmark_selection_policy

    slow, fast = _slow_and_fast_graphs()
    graphs = {"g-slow": slow, "g-fast": fast}
    m_slow = _manifest("f" * 64, "g-slow")
    m_fast = _manifest("e" * 64, "g-fast")
    cases = [{"input": {"words": ["  a ", "b"] * 1500}}]
    policy = benchmark_selection_policy(
        cases, _big_budget_executor, graph_for=lambda m: graphs[m["implementation"]["graph_ref"]]
    )
    assert policy([m_slow, m_fast]) is m_fast
    assert policy([m_fast, m_slow]) is m_fast  # order-independent


def test_selector_tie_breaks_on_lowest_capability_id():
    from verge.evolution import benchmark_selection_policy

    _slow, fast = _slow_and_fast_graphs()
    graphs = {"g": fast}
    m_high = _manifest("f" * 64, "g")
    m_low = _manifest("0" * 64, "g")
    cases = [{"input": {"words": ["  a ", "b"] * 50}}]
    policy = benchmark_selection_policy(
        cases, execute_graph, graph_for=lambda m: graphs["g"]
    )
    assert policy([m_high, m_low]) is m_low
    assert policy([m_low, m_high]) is m_low


def test_make_benchmark_selector_reads_graphs_from_registry():
    from verge.evolution import make_benchmark_selector

    slow, fast = _slow_and_fast_graphs()

    class FakeRegistry:
        def __init__(self):
            self.calls = []

        def get_graph(self, graph_ref):
            self.calls.append(graph_ref)
            return {"g-slow": slow, "g-fast": fast}.get(graph_ref)

    registry = FakeRegistry()
    m_slow = _manifest("f" * 64, "g-slow")
    m_fast = _manifest("e" * 64, "g-fast")
    cases = [{"input": {"words": ["  a ", "b"] * 1500}}]
    policy = make_benchmark_selector(registry, cases, _big_budget_executor)
    assert policy([m_slow, m_fast]) is m_fast
    # cached by graph_ref: repeated selections must not re-benchmark
    before = len(registry.calls)
    assert policy([m_fast, m_slow]) is m_fast
    assert len(registry.calls) == before
    assert set(registry.calls) == {"g-slow", "g-fast"}


def test_selector_handles_missing_graphs_deterministically():
    from verge.evolution import benchmark_selection_policy

    _slow, fast = _slow_and_fast_graphs()
    graphs = {"g": fast}
    m_missing = _manifest("0" * 64, "g-missing")
    m_ok = _manifest("f" * 64, "g")
    cases = [{"input": {"words": ["  a ", "b"] * 50}}]
    policy = benchmark_selection_policy(
        cases, execute_graph, graph_for=lambda m: graphs.get(
            m["implementation"]["graph_ref"]
        )
    )
    # a manifest whose graph cannot be fetched never wins over an executable one
    assert policy([m_missing, m_ok]) is m_ok
    # and if nothing is executable, the lowest capability_id is returned
    assert policy([m_missing]) is m_missing
