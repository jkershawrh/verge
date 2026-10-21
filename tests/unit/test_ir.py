"""TDD — graph IR structural validation and topological ordering (verge.ir).

Red-first discipline: every test below was written and observed failing
before ``verge.ir`` existed (ModuleNotFoundError per test), then driven green.

Public API under test:
- ``verge.ir.validate_graph(graph, *, opset_signatures=None, input_schema=None)``
  → ``list[str]`` of human-readable errors; empty list means valid.
- ``verge.ir.topological_order(nodes)`` → ``list[str]`` of node ids with every
  node after its dependencies; raises ``ValueError("cycle: ...")`` on cycles.

Error classes covered (normative):
- contract-schema conformance via verge.contracts (contract verge.graph)
- duplicate node_ids
- refs to undefined $nodes (in node inputs AND in output_binding)
- malformed ref paths
- cycles — reported as error strings, never raised
- output_binding refs resolve
- with opset_signatures: unknown op, missing/extra input ports, shallow type
  mismatches (any/string/number/boolean/null/list/map), higher-order
  list.map/list.filter config shape, list.filter boolean compatibility
- with input_schema: input.* refs must resolve against the schema

Structural notes: each node has exactly one output by construction of the IR
(there is no output declaration to check); literals (including composites
behind the ``{"literal": ...}`` wrapper) are opaque data, never walked for refs.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
GOLDEN_GRAPH = json.loads(
    (REPO / "contracts" / "examples" / "graph.valid.json").read_text()
)

# Closed op registry used across these tests: op -> {inputs: {port: type},
# output: type}. Type names: any/string/number/boolean/null/list/map.
OPSET = {
    "map.get": {"inputs": {"map": "map", "key": "string"}, "output": "any"},
    "map.keys": {"inputs": {"map": "map"}, "output": "list"},
    "list.map": {"inputs": {"list": "list"}, "output": "list"},
    "list.filter": {"inputs": {"list": "list"}, "output": "list"},
    "list.len": {"inputs": {"list": "list"}, "output": "number"},
    "string.trim": {"inputs": {"value": "string"}, "output": "string"},
    "string.to_lower": {"inputs": {"value": "string"}, "output": "string"},
    "string.eq": {"inputs": {"left": "string", "right": "string"}, "output": "boolean"},
    "math.add": {"inputs": {"left": "number", "right": "number"}, "output": "number"},
    "number.to_string": {"inputs": {"value": "number"}, "output": "string"},
    "any.echo": {"inputs": {"value": "any"}, "output": "any"},
    "debug.flag": {"inputs": {"value": "boolean"}, "output": "boolean"},
    "debug.nothing": {"inputs": {"value": "null"}, "output": "any"},
}

INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "text": {"type": "string"},
        "count": {"type": "integer"},
        "emails": {"type": "array"},
        "user": {"type": "object", "properties": {"name": {"type": "string"}}},
    },
}


def make_graph(nodes, output_binding):
    return {
        "ir_version": "1.0.0",
        "opset_version": "1.0.0",
        "nodes": nodes,
        "output_binding": output_binding,
    }


def trim_node(node_id, value):
    return {"node_id": node_id, "op": "string.trim", "inputs": {"value": value}}


# ---------------------------------------------------------------------------
# Golden example and schema conformance
# ---------------------------------------------------------------------------


def test_golden_graph_example_is_valid():
    from verge.ir import validate_graph

    assert validate_graph(GOLDEN_GRAPH) == []


def test_golden_graph_example_is_valid_with_opset_signatures():
    from verge.ir import validate_graph

    assert validate_graph(GOLDEN_GRAPH, opset_signatures=OPSET) == []


def test_contract_schema_violations_are_reported():
    from verge.ir import validate_graph

    bad = dict(GOLDEN_GRAPH)
    bad["ir_version"] = "2.0.0"
    bad["surprise"] = True
    errors = validate_graph(bad)
    assert errors
    assert all(isinstance(e, str) and e for e in errors)
    assert any("ir_version" in e for e in errors)


def test_non_dict_graph_reports_errors_without_raising():
    from verge.ir import validate_graph

    errors = validate_graph(["not", "a", "graph"])
    assert errors


# ---------------------------------------------------------------------------
# Structural error classes
# ---------------------------------------------------------------------------


def test_duplicate_node_ids_reported():
    from verge.ir import validate_graph

    g = make_graph(
        [
            trim_node("dup", "x"),
            trim_node("dup", "y"),
        ],
        {"ref": "$dup"},
    )
    errors = validate_graph(g)
    assert any("duplicate" in e and "dup" in e for e in errors)


def test_dangling_node_ref_in_inputs_reported():
    from verge.ir import validate_graph

    g = make_graph(
        [trim_node("user", {"ref": "$ghost"})],
        {"ref": "$user"},
    )
    errors = validate_graph(g)
    assert any("$ghost" in e and "undefined" in e for e in errors)


def test_dangling_node_ref_in_output_binding_reported():
    from verge.ir import validate_graph

    g = make_graph([trim_node("user", "x")], {"ref": "$missing"})
    errors = validate_graph(g)
    assert any("$missing" in e and "undefined" in e for e in errors)


def test_malformed_ref_reported():
    from verge.ir import validate_graph

    g = make_graph(
        [trim_node("user", {"ref": "$Bad"})],
        {"ref": "$user"},
    )
    errors = validate_graph(g)
    assert any("$Bad" in e for e in errors)


def test_two_node_cycle_reported_as_error():
    from verge.ir import validate_graph

    g = make_graph(
        [
            trim_node("a", {"ref": "$b"}),
            trim_node("b", {"ref": "$a"}),
        ],
        {"ref": "$a"},
    )
    errors = validate_graph(g)  # must not raise
    assert any(e.startswith("cycle:") for e in errors)


def test_self_cycle_reported():
    from verge.ir import validate_graph

    g = make_graph(
        [trim_node("a", {"ref": "$a"})],
        {"ref": "$a"},
    )
    errors = validate_graph(g)
    assert any(e.startswith("cycle:") and e.endswith("a -> a") for e in errors)


def test_longer_cycle_reported():
    from verge.ir import validate_graph

    g = make_graph(
        [
            trim_node("a", {"ref": "$c"}),
            trim_node("b", {"ref": "$a"}),
            trim_node("c", {"ref": "$b"}),
        ],
        {"ref": "$a"},
    )
    errors = validate_graph(g)
    assert any(e.startswith("cycle:") for e in errors)


# ---------------------------------------------------------------------------
# Opset signature checks (only when opset_signatures is provided)
# ---------------------------------------------------------------------------


def test_unknown_op_reported_with_signatures():
    from verge.ir import validate_graph

    g = make_graph(
        [{"node_id": "n", "op": "string.reverse", "inputs": {"value": "x"}}],
        {"ref": "$n"},
    )
    errors = validate_graph(g, opset_signatures=OPSET)
    assert any("unknown op" in e and "string.reverse" in e for e in errors)


def test_unknown_op_ignored_without_signatures():
    from verge.ir import validate_graph

    g = make_graph(
        [{"node_id": "n", "op": "string.reverse", "inputs": {"whatever": {"ref": "input"}}}],
        {"ref": "$n"},
    )
    assert validate_graph(g) == []


def test_missing_input_port_reported():
    from verge.ir import validate_graph

    g = make_graph(
        [{"node_id": "n", "op": "string.trim", "inputs": {"vale": "x"}}],
        {"ref": "$n"},
    )
    errors = validate_graph(g, opset_signatures=OPSET)
    assert any("missing input port 'value'" in e for e in errors)


def test_extra_input_port_reported():
    from verge.ir import validate_graph

    g = make_graph(
        [{"node_id": "n", "op": "string.trim", "inputs": {"value": "x", "bogus": "y"}}],
        {"ref": "$n"},
    )
    errors = validate_graph(g, opset_signatures=OPSET)
    assert any("unexpected input port 'bogus'" in e for e in errors)


def test_type_mismatch_scalar_literal():
    from verge.ir import validate_graph

    g = make_graph([trim_node("n", 42)], {"ref": "$n"})
    errors = validate_graph(g, opset_signatures=OPSET)
    assert any(
        "input port 'value'" in e and "expects type 'string'" in e and "'number'" in e
        for e in errors
    )


def test_type_mismatch_node_output_ref():
    from verge.ir import validate_graph

    g = make_graph(
        [
            {"node_id": "sum", "op": "math.add", "inputs": {"left": 1, "right": 2}},
            trim_node("text", {"ref": "$sum"}),
        ],
        {"ref": "$text"},
    )
    errors = validate_graph(g, opset_signatures=OPSET)
    assert any("expects type 'string'" in e and "'number'" in e for e in errors)


def test_type_mismatch_composite_literal():
    from verge.ir import validate_graph

    g = make_graph(
        [{"node_id": "n", "op": "string.trim", "inputs": {"value": {"literal": [1, 2]}}}],
        {"ref": "$n"},
    )
    errors = validate_graph(g, opset_signatures=OPSET)
    assert any("expects type 'string'" in e and "'list'" in e for e in errors)


def test_any_port_accepts_anything():
    from verge.ir import validate_graph

    for value in (42, "x", True, None, {"literal": {"a": [1]}}, {"ref": "input.text"}):
        g = make_graph(
            [{"node_id": "n", "op": "any.echo", "inputs": {"value": value}}],
            {"ref": "$n"},
        )
        assert validate_graph(g, opset_signatures=OPSET) == [], value


def test_boolean_and_null_literals_typed_correctly():
    from verge.ir import validate_graph

    ok_flag = make_graph(
        [{"node_id": "n", "op": "debug.flag", "inputs": {"value": True}}],
        {"ref": "$n"},
    )
    assert validate_graph(ok_flag, opset_signatures=OPSET) == []

    bad_flag = make_graph(
        # bool is not int here: 1 must be typed 'number', not 'boolean'
        [{"node_id": "n", "op": "debug.flag", "inputs": {"value": 1}}],
        {"ref": "$n"},
    )
    errors = validate_graph(bad_flag, opset_signatures=OPSET)
    assert any("expects type 'boolean'" in e and "'number'" in e for e in errors)

    ok_null = make_graph(
        [{"node_id": "n", "op": "debug.nothing", "inputs": {"value": None}}],
        {"ref": "$n"},
    )
    assert validate_graph(ok_null, opset_signatures=OPSET) == []

    bad_null = make_graph(
        [{"node_id": "n", "op": "debug.nothing", "inputs": {"value": "x"}}],
        {"ref": "$n"},
    )
    errors = validate_graph(bad_null, opset_signatures=OPSET)
    assert any("expects type 'null'" in e for e in errors)


def test_list_and_map_literals_typed_correctly():
    from verge.ir import validate_graph

    ok = make_graph(
        [{"node_id": "n", "op": "list.len", "inputs": {"list": {"literal": [1, 2]}}}],
        {"ref": "$n"},
    )
    assert validate_graph(ok, opset_signatures=OPSET) == []

    ok_map = make_graph(
        [{"node_id": "n", "op": "map.keys", "inputs": {"map": {"literal": {"a": 1}}}}],
        {"ref": "$n"},
    )
    assert validate_graph(ok_map, opset_signatures=OPSET) == []

    bad = make_graph(
        [{"node_id": "n", "op": "list.len", "inputs": {"list": {"literal": "xy"}}}],
        {"ref": "$n"},
    )
    errors = validate_graph(bad, opset_signatures=OPSET)
    assert any("expects type 'list'" in e and "'string'" in e for e in errors)


def test_node_output_ref_type_matches():
    from verge.ir import validate_graph

    g = make_graph(
        [
            {"node_id": "sum", "op": "math.add", "inputs": {"left": 1, "right": 2}},
            {"node_id": "text", "op": "number.to_string", "inputs": {"value": {"ref": "$sum"}}},
        ],
        {"ref": "$text"},
    )
    assert validate_graph(g, opset_signatures=OPSET) == []


# ---------------------------------------------------------------------------
# Higher-order ops: list.map / list.filter config
# ---------------------------------------------------------------------------


def _list_map(config, node_id="n"):
    return {
        "node_id": node_id,
        "op": "list.map",
        "inputs": {"list": {"ref": "input.emails"}},
        "config": config,
    }


def test_list_map_config_valid():
    from verge.ir import validate_graph

    g = make_graph([_list_map({"op": "string.trim"})], {"ref": "$n"})
    assert validate_graph(g, opset_signatures=OPSET) == []


def test_list_map_config_with_inner_config_valid():
    from verge.ir import validate_graph

    g = make_graph([_list_map({"op": "string.trim", "config": {}})], {"ref": "$n"})
    assert validate_graph(g, opset_signatures=OPSET) == []


def test_list_map_config_missing():
    from verge.ir import validate_graph

    node = _list_map({"op": "string.trim"})
    del node["config"]
    g = make_graph([node], {"ref": "$n"})
    errors = validate_graph(g, opset_signatures=OPSET)
    assert any("config" in e for e in errors)


def test_list_map_config_empty():
    from verge.ir import validate_graph

    g = make_graph([_list_map({})], {"ref": "$n"})
    errors = validate_graph(g, opset_signatures=OPSET)
    assert any("config" in e for e in errors)


def test_list_map_config_unknown_element_op():
    from verge.ir import validate_graph

    g = make_graph([_list_map({"op": "string.reverse"})], {"ref": "$n"})
    errors = validate_graph(g, opset_signatures=OPSET)
    assert any("string.reverse" in e for e in errors)


def test_list_map_config_extra_keys():
    from verge.ir import validate_graph

    g = make_graph([_list_map({"op": "string.trim", "bogus": 1})], {"ref": "$n"})
    errors = validate_graph(g, opset_signatures=OPSET)
    assert any("bogus" in e for e in errors)


def test_list_map_inner_config_must_be_object():
    from verge.ir import validate_graph

    g = make_graph([_list_map({"op": "string.trim", "config": 5})], {"ref": "$n"})
    errors = validate_graph(g, opset_signatures=OPSET)
    assert any("config" in e for e in errors)


def test_list_filter_boolean_element_ok():
    from verge.ir import validate_graph

    g = make_graph(
        [
            {
                "node_id": "n",
                "op": "list.filter",
                "inputs": {"list": {"ref": "input.emails"}},
                "config": {"op": "string.eq", "config": {"right": "keep"}},
            }
        ],
        {"ref": "$n"},
    )
    assert validate_graph(g, opset_signatures=OPSET) == []


def test_list_filter_any_output_element_ok():
    from verge.ir import validate_graph

    g = make_graph(
        [
            {
                "node_id": "n",
                "op": "list.filter",
                "inputs": {"list": {"ref": "input.emails"}},
                "config": {"op": "any.echo"},
            }
        ],
        {"ref": "$n"},
    )
    assert validate_graph(g, opset_signatures=OPSET) == []


def test_list_filter_non_boolean_element_reported():
    from verge.ir import validate_graph

    g = make_graph(
        [
            {
                "node_id": "n",
                "op": "list.filter",
                "inputs": {"list": {"ref": "input.emails"}},
                "config": {"op": "string.trim"},
            }
        ],
        {"ref": "$n"},
    )
    errors = validate_graph(g, opset_signatures=OPSET)
    assert any("boolean" in e and "string.trim" in e for e in errors)


def test_higher_order_config_not_checked_without_signatures():
    from verge.ir import validate_graph

    g = make_graph(
        [
            {
                "node_id": "n",
                "op": "list.filter",
                "inputs": {"list": {"ref": "input.emails"}},
                "config": {"op": "not.an.op", "junk": True},
            }
        ],
        {"ref": "$n"},
    )
    assert validate_graph(g) == []


def test_malformed_opset_signature_reported():
    from verge.ir import validate_graph

    g = make_graph([trim_node("n", "x")], {"ref": "$n"})
    errors = validate_graph(g, opset_signatures={"string.trim": {"inputs": "bogus"}})
    assert any("malformed opset signature" in e for e in errors)


# ---------------------------------------------------------------------------
# input_schema checks
# ---------------------------------------------------------------------------


def test_input_schema_missing_property_reported():
    from verge.ir import validate_graph

    g = make_graph([trim_node("n", {"ref": "input.absent"})], {"ref": "$n"})
    errors = validate_graph(g, input_schema=INPUT_SCHEMA)
    assert any("input.absent" in e and "input_schema" in e for e in errors)


def test_input_schema_resolvable_path_ok():
    from verge.ir import validate_graph

    g = make_graph([trim_node("n", {"ref": "input.user.name"})], {"ref": "$n"})
    assert validate_graph(g, input_schema=INPUT_SCHEMA) == []
    assert validate_graph(g, opset_signatures=OPSET, input_schema=INPUT_SCHEMA) == []


def test_input_schema_type_mismatch_reported():
    from verge.ir import validate_graph

    # input.count is an integer in the schema; string.trim wants a string
    g = make_graph([trim_node("n", {"ref": "input.count"})], {"ref": "$n"})
    errors = validate_graph(g, opset_signatures=OPSET, input_schema=INPUT_SCHEMA)
    assert any("expects type 'string'" in e and "'number'" in e for e in errors)


def test_input_schema_walk_into_scalar_reported():
    from verge.ir import validate_graph

    g = make_graph([trim_node("n", {"ref": "input.text.deeper"})], {"ref": "$n"})
    errors = validate_graph(g, input_schema=INPUT_SCHEMA)
    assert any("input.text.deeper" in e for e in errors)


def test_input_schema_output_binding_ref_checked():
    from verge.ir import validate_graph

    g = make_graph([trim_node("n", "x")], {"ref": "input.absent"})
    errors = validate_graph(g, input_schema=INPUT_SCHEMA)
    assert any("input.absent" in e for e in errors)


def test_input_schema_root_type_used():
    from verge.ir import validate_graph

    g = make_graph(
        [
            {
                "node_id": "n",
                "op": "map.get",
                "inputs": {"map": {"ref": "input"}, "key": "text"},
            }
        ],
        {"ref": "$n"},
    )
    assert validate_graph(g, opset_signatures=OPSET, input_schema=INPUT_SCHEMA) == []


def test_no_input_schema_no_path_checks():
    from verge.ir import validate_graph

    g = make_graph([trim_node("n", {"ref": "input.anything.at.all"})], {"ref": "$n"})
    assert validate_graph(g) == []


# ---------------------------------------------------------------------------
# topological_order
# ---------------------------------------------------------------------------


def test_topological_order_linear():
    from verge.ir import topological_order

    nodes = [
        {"node_id": "c", "op": "string.trim", "inputs": {"value": {"ref": "$b"}}},
        {"node_id": "b", "op": "string.trim", "inputs": {"value": {"ref": "$a"}}},
        {"node_id": "a", "op": "string.trim", "inputs": {"value": "x"}},
    ]
    order = topological_order(nodes)
    assert order == ["a", "b", "c"]


def test_topological_order_diamond_stable():
    from verge.ir import topological_order

    nodes = [
        {"node_id": "d", "op": "string.trim", "inputs": {"value": {"ref": "$b"}}},
        {"node_id": "b", "op": "string.trim", "inputs": {"value": {"ref": "$a"}}},
        {"node_id": "c", "op": "string.trim", "inputs": {"value": {"ref": "$a"}}},
        {"node_id": "a", "op": "string.trim", "inputs": {"value": "x"}},
    ]
    # Stable Kahn: at each step the FIRST ready node in original list order is
    # placed. After 'a' and 'b', both 'c' and 'd' are ready and 'd' sits earlier
    # in the list, so 'd' precedes 'c' — still a valid topological order.
    order = topological_order(nodes)
    assert order == ["a", "b", "d", "c"]
    position = {nid: i for i, nid in enumerate(order)}
    for node in nodes:
        for value in node["inputs"].values():
            if isinstance(value, dict) and "ref" in value:
                ref = value["ref"]
                if ref.startswith("$"):
                    assert position[ref[1:]] < position[node["node_id"]]


def test_topological_order_empty():
    from verge.ir import topological_order

    assert topological_order([]) == []


def test_topological_order_cycle_raises():
    from verge.ir import topological_order

    nodes = [
        {"node_id": "a", "op": "string.trim", "inputs": {"value": {"ref": "$b"}}},
        {"node_id": "b", "op": "string.trim", "inputs": {"value": {"ref": "$a"}}},
    ]
    with pytest.raises(ValueError, match=r"^cycle:"):
        topological_order(nodes)


def test_topological_order_duplicate_ids_raise():
    from verge.ir import topological_order

    nodes = [trim_node("dup", "x"), trim_node("dup", "y")]
    with pytest.raises(ValueError, match="duplicate node_id"):
        topological_order(nodes)


def test_topological_order_ignores_dangling_refs():
    from verge.ir import topological_order

    # documented behavior: ordering is a pure ordering utility; refs to nodes
    # that do not exist are ignored (validation is validate_graph's job)
    nodes = [{"node_id": "solo", "op": "string.trim", "inputs": {"value": {"ref": "$ghost"}}}]
    assert topological_order(nodes) == ["solo"]
