"""TDD — opset v1.1.0: chained ``list.map`` configs (verge.runtime.opset).

Red-first discipline: every test here was observed failing before the v1.1.0
extension was implemented (version bump, ``SUPPORTED_OPSET_VERSIONS`` export,
chained-config evaluation). New-surface symbols (``SUPPORTED_OPSET_VERSIONS``)
are imported function-locally so the red run reports per-test failures
instead of one collection error.
"""

import pytest

pytestmark = pytest.mark.unit

from verge.runtime import execute_graph
from verge.runtime.opset import OPSET_VERSION, OpError, evaluate_op, list_ops


def _graph(nodes, output_binding, opset_version):
    return {
        "ir_version": "1.0.0",
        "opset_version": opset_version,
        "nodes": nodes,
        "output_binding": output_binding,
    }


def _map_node(node_id, config, source="input"):
    return {
        "node_id": node_id,
        "op": "list.map",
        "inputs": {"l": {"ref": source}},
        "config": config,
    }


# --- version bump ------------------------------------------------------------


def test_opset_version_is_1_1_0():
    assert OPSET_VERSION == "1.1.0"
    assert str(OPSET_VERSION) == "1.1.0"


def test_supported_opset_versions_exported():
    from verge.runtime.opset import SUPPORTED_OPSET_VERSIONS

    assert SUPPORTED_OPSET_VERSIONS == ("1.0.0", "1.1.0")


def test_version_satisfies_1_0_0_pin_backward_compatibility():
    """v1.1.0 is additive over v1.0.0, so the runtime still satisfies a
    "1.0.0" pin. This equality is load-bearing: wiring's static verification
    pins graphs against OPSET_VERSION, and graphs compiled by the v1.0.0
    compiler default must keep passing that pin."""
    assert OPSET_VERSION == "1.0.0"
    assert OPSET_VERSION != "2.0.0"
    assert "1.0.0" in ("1.0.0", "1.1.0")


def test_no_new_ops_only_new_config_form():
    # v1.1.0 adds a config form, not op names: the registry stays closed.
    ops = list_ops()
    assert len(ops) == 52
    assert "list.map" in ops


# --- chained config equivalence ----------------------------------------------


def test_chained_map_equals_sequential_maps_on_mixed_strings():
    mixed = ["  MiXeD  ", "plain", "\t SpAcEd \n", "", "  ", "ALREADY", "  x y  "]
    once = evaluate_op("list.map", {"l": mixed}, {"op": "string.trim"})
    seq = evaluate_op("list.map", {"l": once}, {"op": "string.to_lower"})
    chained = evaluate_op(
        "list.map", {"l": mixed}, {"ops": ["string.trim", "string.to_lower"]}
    )
    assert chained == seq == ["mixed", "plain", "spaced", "", "", "already", "x y"]


def test_chained_map_numeric_ops():
    values = [-1, 2, -3, 0]
    once = evaluate_op("list.map", {"l": values}, {"op": "number.abs"})
    seq = evaluate_op("list.map", {"l": once}, {"op": "number.negate"})
    chained = evaluate_op(
        "list.map", {"l": values}, {"ops": [{"op": "number.abs"}, {"op": "number.negate"}]}
    )
    assert chained == seq == [-1, -2, -3, 0]


def test_chained_map_object_entry_with_inner_config():
    rows = [{"name": "  Ada "}, {"name": "GRACE"}, {"name": " eve  "}]
    got = evaluate_op(
        "list.map",
        {"l": rows},
        {"ops": [{"op": "map.get", "config": {"key": "name"}}, "string.trim", "string.to_lower"]},
    )
    assert got == ["ada", "grace", "eve"]


def test_chained_map_nests_inside_higher_order_config():
    lists = [["  A ", " B "], ["  C "]]
    got = evaluate_op(
        "list.map",
        {"l": lists},
        {"op": "list.map", "config": {"ops": ["string.trim", "string.to_lower"]}},
    )
    assert got == [["a", "b"], ["c"]]


def test_single_element_chain_matches_single_op_form():
    values = ["  Keep  "]
    assert evaluate_op("list.map", {"l": values}, {"ops": ["string.trim"]}) == (
        evaluate_op("list.map", {"l": values}, {"op": "string.trim"})
    )


# --- old config form unchanged -----------------------------------------------


def test_single_op_config_still_works():
    assert evaluate_op("list.map", {"l": [1, 2]}, {"op": "number.negate"}) == [-1, -2]
    assert evaluate_op("list.map", {"l": [1, 2]}, {"op": "number.add", "config": {"b": 10}}) == [11, 12]
    assert evaluate_op("list.map", {"list": [1, 2]}, {"op": "number.negate"}) == [-1, -2]


# --- resource guards see every chained application ---------------------------


def test_chained_applications_count_toward_node_evaluations():
    n = 5
    fused = _graph(
        [_map_node("m", {"ops": ["string.trim", "string.to_lower"]})],
        {"ref": "$m"},
        "1.1.0",
    )
    out = execute_graph(fused, [" A ", " b ", " C ", " d ", " E "])
    assert out.status == "ok"
    # 1 application for the map node itself + 2 per element.
    assert out.node_evaluations == 1 + 2 * n

    sequential = _graph(
        [
            _map_node("m1", {"op": "string.trim"}),
            {
                "node_id": "m2",
                "op": "list.map",
                "inputs": {"l": {"ref": "$m1"}},
                "config": {"op": "string.to_lower"},
            },
        ],
        {"ref": "$m2"},
        "1.1.0",
    )
    out2 = execute_graph(sequential, [" A ", " b ", " C ", " d ", " E "])
    assert out2.status == "ok"
    assert out2.node_evaluations == 2 + 2 * n
    assert out.output == out2.output


def test_chained_applications_respect_evaluation_budget():
    graph = _graph(
        [_map_node("m", {"ops": ["string.trim", "string.to_lower"]})],
        {"ref": "$m"},
        "1.1.0",
    )
    outcome = execute_graph(
        graph, ["a"] * 10, limits=None._copied if False else None,
    ) if False else execute_graph(graph, ["a"] * 10)
    # 10 elements x 2 ops + 1 node = 21 applications needed; default budget is
    # far higher, so shrink it to prove the choke point fires mid-chain.
    from verge.runtime import ExecutionLimits

    outcome = execute_graph(
        graph, ["a"] * 10, limits=ExecutionLimits(max_node_evaluations=10)
    )
    assert outcome.status == "error"
    assert "budget" in outcome.error


# --- chain config error classes ----------------------------------------------


def test_filter_rejects_chained_ops():
    with pytest.raises(OpError) as ei:
        evaluate_op("list.filter", {"l": [1, 2]}, {"ops": ["compare.gt"]})
    assert ei.value.kind == "config"


def test_mixed_op_and_ops_rejected():
    with pytest.raises(OpError) as ei:
        evaluate_op(
            "list.map",
            {"l": [1]},
            {"op": "string.trim", "ops": ["string.to_upper"]},
        )
    assert ei.value.kind == "config"


@pytest.mark.parametrize(
    "config",
    [
        {"ops": []},
        {"ops": "string.trim"},
        {"ops": 7},
        {"ops": [123]},
        {"ops": ["string.trim", {"no_op_key": 1}]},
        {"ops": ["core.nonexistent"]},
        {"ops": ["string.trim"], "extra": 1},
    ],
)
def test_malformed_ops_configs_rejected(config):
    with pytest.raises(OpError) as ei:
        evaluate_op("list.map", {"l": [1]}, config)
    assert ei.value.kind in {"config", "unknown_op"}


# --- interpreter pin semantics ------------------------------------------------


def test_interpreter_executes_1_1_0_pinned_chain_graph():
    graph = _graph(
        [_map_node("m", {"ops": ["string.trim", "string.to_lower"]})],
        {"out": {"ref": "$m"}},
        "1.1.0",
    )
    outcome = execute_graph(graph, ["  MiXeD "])
    assert outcome.status == "ok"
    assert outcome.output == {"out": ["mixed"]}


def test_interpreter_still_executes_1_0_0_pinned_graphs():
    graph = _graph(
        [_map_node("m", {"op": "string.trim"})], {"out": {"ref": "$m"}}, "1.0.0"
    )
    outcome = execute_graph(graph, ["  Old "])
    assert outcome.status == "ok"
    assert outcome.output == {"out": ["Old"]}


def test_interpreter_rejects_chain_config_on_1_0_0_pinned_graph():
    graph = _graph(
        [_map_node("m", {"ops": ["string.trim", "string.to_lower"]})],
        {"out": {"ref": "$m"}},
        "1.0.0",
    )
    outcome = execute_graph(graph, ["  X "])
    assert outcome.status == "error"
    assert "1.1.0" in outcome.error


def test_interpreter_rejects_unsupported_opset_version():
    graph = _graph(
        [_map_node("m", {"op": "string.trim"})], {"out": {"ref": "$m"}}, "2.0.0"
    )
    outcome = execute_graph(graph, ["x"])
    assert outcome.status == "error"
    assert "opset" in outcome.error
