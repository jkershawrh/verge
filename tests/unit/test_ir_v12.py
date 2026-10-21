"""TDD — IR static validation for opset v1.2 chain forms (verge.ir.graph).

Red-first discipline: every acceptance test here was observed failing
against the v1.1-era validator (chain configs rejected as ``unexpected
keys: ops``; ``logic.case`` an unknown op; opset feature floors unchecked)
before the v1.2 extension was implemented. Tests whose name ends in
``_compat_fence`` assert unchanged v1.0/v1.1 validation behavior.

Mission (DECISION_LOG D-016): static validation must

- accept the new config forms (per-stage ``{"op": ..., "config": {...}}``
  chain entries on ``list.map`` AND ``list.filter``, plus ``logic.case``
  nodes),
- reject ``list.filter`` chains whose FINAL op returns non-boolean,
- reject unknown ops inside per-op config chains,
- reject malformed per-op config objects,
- and (pin honesty, mirroring the interpreter) reject graphs whose opset
  pin predates the features they use.

The signatures used are the REAL runtime signatures, so these tests
exercise the exact surface the compiler and the evolution validator see.
"""

import pytest

pytestmark = pytest.mark.unit

from verge.compiler import compile_trace_with_errors
from verge.ir import validate_graph
from verge.runtime import list_ops, op_signature

SIGS = {op: op_signature(op) for op in list_ops()}


def make_graph(nodes, output_binding, opset_version="1.2.0"):
    return {
        "ir_version": "1.0.0",
        "opset_version": opset_version,
        "nodes": nodes,
        "output_binding": output_binding,
    }


def map_node(config, node_id="m"):
    return {
        "node_id": node_id,
        "op": "list.map",
        "inputs": {"l": {"ref": "input"}},
        "config": config,
    }


def filter_node(config, node_id="f"):
    return {
        "node_id": node_id,
        "op": "list.filter",
        "inputs": {"l": {"ref": "input"}},
        "config": config,
    }


# --- acceptance: the new config forms -------------------------------------------


def test_map_chain_with_per_stage_configs_accepted():
    g = make_graph(
        [
            map_node(
                {
                    "ops": [
                        {"op": "map.get", "config": {"key": "user"}},
                        {"op": "map.get", "config": {"key": "name"}},
                        "string.trim",
                    ]
                }
            )
        ],
        {"ref": "$m"},
    )
    assert validate_graph(g, opset_signatures=SIGS) == []


def test_map_chain_mixed_entry_forms_accepted():
    g = make_graph(
        [
            map_node(
                {
                    "ops": [
                        {"op": "map.get", "config": {"key": "a"}},
                        "core.identity",
                        {"op": "string.to_upper"},
                    ]
                }
            )
        ],
        {"ref": "$m"},
    )
    assert validate_graph(g, opset_signatures=SIGS) == []


def test_map_chain_name_only_accepted_at_1_1_0_pin():
    g = make_graph(
        [map_node({"ops": ["string.trim", "string.to_lower"]})],
        {"ref": "$m"},
        "1.1.0",
    )
    assert validate_graph(g, opset_signatures=SIGS) == []


def test_filter_chain_accepted():
    g = make_graph(
        [
            filter_node(
                {
                    "ops": [
                        {"op": "map.get", "config": {"key": "active"}},
                        {"op": "compare.eq", "config": {"b": True}},
                    ]
                }
            )
        ],
        {"ref": "$f"},
    )
    assert validate_graph(g, opset_signatures=SIGS) == []


def test_filter_chain_with_any_output_final_op_accepted():
    g = make_graph(
        [filter_node({"ops": [{"op": "map.get", "config": {"key": "flag"}}]})],
        {"ref": "$f"},
    )
    assert validate_graph(g, opset_signatures=SIGS) == []


def test_filter_chain_compare_gt_threshold_accepted():
    g = make_graph(
        [
            filter_node(
                {
                    "ops": [
                        {"op": "map.get", "config": {"key": "score"}},
                        {"op": "compare.gt", "config": {"b": 50}},
                    ]
                }
            )
        ],
        {"ref": "$f"},
    )
    assert validate_graph(g, opset_signatures=SIGS) == []


def test_logic_case_node_accepted():
    g = make_graph(
        [
            {
                "node_id": "c",
                "op": "logic.case",
                "inputs": {"value": {"ref": "input"}},
                "config": {
                    "cases": [{"gte": 80, "then": "high"}, {"gte": 50, "then": "medium"}],
                    "default": "low",
                },
            }
        ],
        {"ref": "$c"},
    )
    assert validate_graph(g, opset_signatures=SIGS) == []


def test_nested_chain_entry_config_accepted():
    """A chain entry whose own inner config is a nested chain is accepted
    statically (one level of signature checking; deeper nesting remains
    the runtime's job — documented best-effort boundary)."""
    g = make_graph(
        [map_node({"ops": [{"op": "list.map", "config": {"ops": ["string.trim"]}}]})],
        {"ref": "$m"},
    )
    assert validate_graph(g, opset_signatures=SIGS) == []


# --- rejection: filter chains must end boolean-compatible ------------------------


def test_filter_chain_final_op_non_boolean_rejected():
    g = make_graph(
        [
            filter_node(
                {
                    "ops": [
                        {"op": "map.get", "config": {"key": "name"}},
                        "string.trim",
                    ]
                }
            )
        ],
        {"ref": "$f"},
    )
    errors = validate_graph(g, opset_signatures=SIGS)
    assert any("boolean" in e and "string.trim" in e for e in errors)


def test_filter_chain_single_entry_non_boolean_rejected():
    g = make_graph([filter_node({"ops": ["string.to_upper"]})], {"ref": "$f"})
    errors = validate_graph(g, opset_signatures=SIGS)
    assert any("boolean" in e for e in errors)


def test_filter_chain_final_op_object_entry_non_boolean_rejected():
    g = make_graph(
        [filter_node({"ops": [{"op": "map.get", "config": {"key": "n"}}, {"op": "number.abs"}]})],
        {"ref": "$f"},
    )
    errors = validate_graph(g, opset_signatures=SIGS)
    assert any("boolean" in e and "number.abs" in e for e in errors)


# --- rejection: unknown ops and malformed entries --------------------------------


@pytest.mark.parametrize(
    "entries",
    [
        ["logic.nonexistent"],
        [{"op": "no.such_op"}],
        ["string.trim", {"op": "map.missing"}],
    ],
    ids=["name-only", "object-entry", "late-position"],
)
def test_unknown_ops_in_per_op_config_chains_rejected(entries):
    g = make_graph([map_node({"ops": entries})], {"ref": "$m"})
    errors = validate_graph(g, opset_signatures=SIGS)
    assert any("unknown element op" in e for e in errors), entries


@pytest.mark.parametrize(
    "config",
    [
        {"ops": []},
        {"ops": "string.trim"},
        {"ops": 7},
        {"ops": [123]},
        {"ops": [None]},
        {"ops": [{"config": {}}]},
        {"ops": [{"op": 5}]},
        {"ops": [{"op": "string.trim", "extra": 1}]},
        {"ops": [{"op": "string.trim", "config": 5}]},
        {"ops": ["string.trim"], "extra": 1},
        {"op": "string.trim", "ops": ["string.to_upper"]},
    ],
    ids=[
        "empty-ops",
        "ops-string",
        "ops-number",
        "entry-number",
        "entry-null",
        "entry-missing-op-key",
        "entry-op-not-string",
        "entry-extra-keys",
        "entry-config-not-object",
        "top-level-extra-keys",
        "mixed-op-and-ops",
    ],
)
def test_malformed_per_op_config_objects_rejected(config):
    g = make_graph([map_node(config)], {"ref": "$m"})
    assert validate_graph(g, opset_signatures=SIGS) != []


def test_chain_entry_element_port_conflict_rejected():
    g = make_graph(
        [map_node({"ops": [{"op": "string.trim", "config": {"value": "x"}}]})],
        {"ref": "$m"},
    )
    errors = validate_graph(g, opset_signatures=SIGS)
    assert any("conflicts with the element port" in e for e in errors)


def test_chain_entry_with_unbound_port_rejected():
    g = make_graph([map_node({"ops": [{"op": "map.get"}]})], {"ref": "$m"})
    errors = validate_graph(g, opset_signatures=SIGS)
    assert any("key" in e for e in errors)


# --- pin honesty: opset feature floors -------------------------------------------


def test_map_chain_below_1_1_0_pin_rejected():
    g = make_graph([map_node({"ops": ["string.trim"]})], {"ref": "$m"}, "1.0.0")
    errors = validate_graph(g, opset_signatures=SIGS)
    assert any("1.1.0" in e for e in errors)


def test_filter_chain_below_1_2_0_pin_rejected():
    config = {
        "ops": [
            {"op": "map.get", "config": {"key": "score"}},
            {"op": "compare.gt", "config": {"b": 50}},
        ]
    }
    for pin in ("1.0.0", "1.1.0"):
        g = make_graph([filter_node(config)], {"ref": "$f"}, pin)
        errors = validate_graph(g, opset_signatures=SIGS)
        assert any("1.2.0" in e for e in errors), pin


def test_logic_case_below_1_2_0_pin_rejected():
    g = make_graph(
        [
            {
                "node_id": "c",
                "op": "logic.case",
                "inputs": {"value": {"ref": "input"}},
                "config": {"cases": []},
            }
        ],
        {"ref": "$c"},
        "1.1.0",
    )
    errors = validate_graph(g, opset_signatures=SIGS)
    assert any("1.2.0" in e for e in errors)


def test_chain_entry_logic_case_below_1_2_0_pin_rejected():
    g = make_graph(
        [map_node({"ops": [{"op": "logic.case", "config": {"cases": []}}]})],
        {"ref": "$m"},
        "1.1.0",
    )
    errors = validate_graph(g, opset_signatures=SIGS)
    assert any("1.2.0" in e for e in errors)


def test_unparseable_pin_defers_to_the_runtime_pin_gate():
    """A pin that is not x.y.z cannot be floor-compared statically; the
    interpreter's supported-version gate owns rejecting it."""
    g = make_graph([map_node({"ops": ["string.trim"]})], {"ref": "$m"}, "latest")
    assert validate_graph(g, opset_signatures=SIGS) == []


# --- unchanged behavior fences ----------------------------------------------------


def test_single_op_form_still_validates_compat_fence():
    g = make_graph([map_node({"op": "string.trim"})], {"ref": "$m"}, "1.0.0")
    assert validate_graph(g, opset_signatures=SIGS) == []


def test_single_op_filter_boolean_check_unchanged_compat_fence():
    g = make_graph([filter_node({"op": "string.trim"})], {"ref": "$f"}, "1.0.0")
    errors = validate_graph(g, opset_signatures=SIGS)
    assert any("boolean" in e and "string.trim" in e for e in errors)


def test_chain_configs_not_checked_without_signatures_compat_fence():
    g = make_graph([map_node({"ops": [123]})], {"ref": "$m"})
    assert validate_graph(g) == []


# --- end-to-end: the compiler's static-validation door opens for chains ------------


def test_compiler_accepts_chain_config_traces_at_1_2_0():
    trace = {
        "trace_id": "d" * 64,
        "model": {"identity": "simulated:v12@1", "kind": "simulated"},
        "task_digest": "e" * 64,
        "steps": [
            {
                "step_id": "s0",
                "op": "map.get",
                "inputs": {"map": {"ref": "input"}, "key": "rows"},
            },
            {
                "step_id": "s1",
                "op": "list.map",
                "inputs": {"l": {"ref": "$s0"}},
                "config": {
                    "ops": [
                        {"op": "map.get", "config": {"key": "name"}},
                        "string.trim",
                    ]
                },
            },
        ],
        "output_binding": {"ref": "$s1"},
        "created_at": "2026-10-21T00:00:00Z",
    }
    graph, errors = compile_trace_with_errors(
        trace, opset_signatures=SIGS, opset_version="1.2.0"
    )
    assert errors == []
    assert graph is not None
    assert graph["opset_version"] == "1.2.0"
    assert validate_graph(graph, opset_signatures=SIGS) == []
