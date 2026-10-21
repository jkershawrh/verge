"""TDD — opset v1.2.0: composed element operations (verge.runtime.opset).

Red-first discipline: every test for a v1.2 feature was observed failing
against the v1.1.0 runtime before implementation (``logic.case`` an unknown
op, ``list.filter`` chains rejected as config errors, version constants,
interpreter pin floors, chain-entry signature validation). Tests whose name
ends in ``_compat_fence`` assert pre-existing v1.0/v1.1 behavior that must
survive v1.2 unchanged — they are regression fences, green before and after.

Mission (DECISION_LOG D-016), three bounded features:

1. **Per-op configs in element chains** — ``{"ops": [...]}`` entries accept
   ``{"op": <name>, "config": {...}}`` objects; each stage's element binds
   to the entry op's first declared port, the stage config binds the
   remaining ports. (The map-chain runtime behavior shipped with v1.1.0;
   v1.2 adds filter chains, static entry validation and IR acceptance.)
2. **Composed filter predicates** — ``list.filter`` accepts the same chain
   form; the final op must be boolean-compatible (declared output
   ``boolean`` or ``any``), checked statically at config resolution.
3. **``logic.case``** — first-match threshold mapping over ``gte`` cases
   with a ``default``; non-number values fail open to the default.
"""

import pytest

pytestmark = pytest.mark.unit

from verge.runtime import execute_graph
from verge.runtime.opset import (
    OPSET_VERSION,
    OpError,
    evaluate_op,
    list_ops,
    op_signature,
)

GRADES_CONFIG = {
    "cases": [{"gte": 80, "then": "high"}, {"gte": 50, "then": "medium"}],
    "default": "low",
}

USERS = [
    {"name": "ada", "active": True, "score": 95},
    {"name": "bob", "active": False, "score": 72},
    {"name": "cyd", "active": True, "score": 48},
]


def _graph(nodes, output_binding, opset_version="1.2.0"):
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


def _filter_node(node_id, config, source="input"):
    return {
        "node_id": node_id,
        "op": "list.filter",
        "inputs": {"l": {"ref": source}},
        "config": config,
    }


# --- version bump and registry -------------------------------------------------


def test_opset_version_is_1_2_0():
    assert OPSET_VERSION == "1.2.0"
    assert str(OPSET_VERSION) == "1.2.0"
    assert OPSET_VERSION != "1.3.0"


def test_supported_opset_versions_exported():
    from verge.runtime.opset import SUPPORTED_OPSET_VERSIONS

    assert SUPPORTED_OPSET_VERSIONS == ("1.0.0", "1.1.0", "1.2.0")


def test_version_satisfies_older_pins_backward_compatibility():
    """v1.2.0 is additive over v1.0.0 and v1.1.0, so the runtime still
    satisfies both pins (load-bearing for injected static-verification pins
    and graphs compiled with older compiler defaults)."""
    assert OPSET_VERSION == "1.0.0"
    assert OPSET_VERSION == "1.1.0"
    assert OPSET_VERSION != "2.0.0"


def test_registry_gains_exactly_logic_case():
    ops = list_ops()
    assert "logic.case" in ops
    assert len(ops) == 53
    assert ops == sorted(ops)  # deterministic order


def test_logic_case_signature():
    assert op_signature("logic.case") == {"inputs": {"value": "any"}, "output": "any"}
    # logic.case is a plain first-order op, not higher-order
    assert "higher_order" not in op_signature("logic.case")


# --- feature 1: per-op configs in element chains --------------------------------


def test_map_chain_map_get_then_string_trim_with_stage_key_config():
    rows = [
        {"name": "  Ada Lovelace "},
        {"name": "grace"},
        {"name": "\t eve \n"},
    ]
    got = evaluate_op(
        "list.map",
        {"l": rows},
        {"ops": [{"op": "map.get", "config": {"key": "name"}}, "string.trim"]},
    )
    assert got == ["Ada Lovelace", "grace", "eve"]


def test_map_chain_per_stage_key_configs_project_nested_records():
    """The D2 unlock: chained map.get stages with DIFFERENT keys per stage."""
    rows = [
        {"user": {"name": "  Ada Lovelace "}},
        {"user": {"name": "grace"}},
    ]
    got = evaluate_op(
        "list.map",
        {"l": rows},
        {
            "ops": [
                {"op": "map.get", "config": {"key": "user"}},
                {"op": "map.get", "config": {"key": "name"}},
                "string.trim",
            ]
        },
    )
    assert got == ["Ada Lovelace", "grace"]


def test_map_chain_mixed_name_only_and_config_entries():
    rows = [{"user": {"name": " ADA "}}, {"user": {"name": "eve"}}]
    got = evaluate_op(
        "list.map",
        {"l": rows},
        {
            "ops": [
                {"op": "map.get", "config": {"key": "user"}},
                "core.identity",
                {"op": "map.get", "config": {"key": "name"}},
                "string.trim",
            ]
        },
    )
    assert got == ["ADA", "eve"]


def test_map_chain_stage_config_splits_port_bindings_from_element_config():
    """'key' is a port binding of the stage op; 'default' is the stage op's
    own config — the split rule applies per stage."""
    rows = [{"name": "ada"}, {"nick": None}, {}]
    got = evaluate_op(
        "list.map",
        {"l": rows},
        {"ops": [{"op": "map.get", "config": {"key": "nick", "default": "none"}}]},
    )
    assert got == ["none", None, "none"]


def test_map_chain_name_only_form_still_works_compat_fence():
    assert evaluate_op(
        "list.map", {"l": [" A ", " b "]}, {"ops": ["string.trim", "string.to_lower"]}
    ) == ["a", "b"]


def test_single_op_form_still_works_compat_fence():
    assert evaluate_op("list.map", {"l": [1, 2]}, {"op": "number.negate"}) == [-1, -2]
    assert evaluate_op(
        "list.map", {"l": [1, 2]}, {"op": "number.add", "config": {"b": 10}}
    ) == [11, 12]


def test_chain_entry_with_unbound_port_rejected_at_config_time():
    """D-016: each chain element validates against its op signature — every
    non-element port must be bound by the stage config, before any element
    is applied (fail fast, even for an empty list)."""
    with pytest.raises(OpError) as ei:
        evaluate_op("list.map", {"l": []}, {"ops": ["compare.gt"]})
    assert ei.value.kind == "config"
    assert "compare.gt" in str(ei.value)
    assert "'b'" in str(ei.value)

    with pytest.raises(OpError) as ei:
        evaluate_op("list.map", {"l": []}, {"ops": [{"op": "map.get"}]})
    assert ei.value.kind == "config"
    assert "'key'" in str(ei.value)


def test_chain_entry_element_port_conflict_rejected():
    with pytest.raises(OpError) as ei:
        evaluate_op(
            "list.map",
            {"l": []},
            {"ops": [{"op": "string.trim", "config": {"value": "owned by element"}}]},
        )
    assert ei.value.kind == "config"


# --- feature 2: composed filter predicates --------------------------------------


def test_filter_chain_by_field_equality():
    got = evaluate_op(
        "list.filter",
        {"l": USERS},
        {
            "ops": [
                {"op": "map.get", "config": {"key": "active"}},
                {"op": "compare.eq", "config": {"b": True}},
            ]
        },
    )
    assert got == [USERS[0], USERS[2]]


def test_filter_chain_matches_single_op_projection_on_boolean_fields():
    chain = evaluate_op(
        "list.filter",
        {"l": USERS},
        {
            "ops": [
                {"op": "map.get", "config": {"key": "active"}},
                {"op": "compare.eq", "config": {"b": True}},
            ]
        },
    )
    single = evaluate_op(
        "list.filter", {"l": USERS}, {"op": "map.get", "config": {"key": "active"}}
    )
    assert chain == single == [USERS[0], USERS[2]]


def test_filter_chain_compare_gt_threshold():
    got = evaluate_op(
        "list.filter",
        {"l": USERS},
        {
            "ops": [
                {"op": "map.get", "config": {"key": "score"}},
                {"op": "compare.gt", "config": {"b": 50}},
            ]
        },
    )
    assert got == [USERS[0], USERS[1]]


def test_filter_chain_final_op_must_be_boolean_compatible():
    config = {"ops": [{"op": "map.get", "config": {"key": "name"}}, "string.trim"]}
    # empty list: the rejection is static (config resolution), not per-element
    with pytest.raises(OpError) as ei:
        evaluate_op("list.filter", {"l": []}, config)
    assert ei.value.kind == "non_boolean_predicate"
    assert "string.trim" in str(ei.value)
    assert "boolean" in str(ei.value)


def test_filter_chain_any_output_final_op_dynamically_checked():
    """Final ops with declared output 'any' pass the static check; the
    per-element dynamic check stays as defense in depth."""
    keep = evaluate_op(
        "list.filter",
        {"l": USERS},
        {"ops": [{"op": "map.get", "config": {"key": "active"}}]},
    )
    assert keep == [USERS[0], USERS[2]]
    with pytest.raises(OpError) as ei:
        evaluate_op(
            "list.filter",
            {"l": [{"name": "x"}]},
            {"ops": [{"op": "map.get", "config": {"key": "name"}}]},
        )
    assert ei.value.kind == "non_boolean_predicate"


def test_filter_chain_nests_inside_map_chain_entry():
    groups = [
        [{"v": 1}, {"v": 5}],
        [{"v": 9}],
    ]
    got = evaluate_op(
        "list.map",
        {"l": groups},
        {
            "ops": [
                {
                    "op": "list.filter",
                    "config": {
                        "ops": [
                            {"op": "map.get", "config": {"key": "v"}},
                            {"op": "compare.gt", "config": {"b": 4}},
                        ]
                    },
                }
            ]
        },
    )
    assert got == [[{"v": 5}], [{"v": 9}]]


def test_filter_chain_applications_count_toward_node_evaluations():
    graph = _graph(
        [
            _filter_node(
                "f",
                {
                    "ops": [
                        {"op": "map.get", "config": {"key": "active"}},
                        {"op": "compare.eq", "config": {"b": True}},
                    ]
                },
            )
        ],
        {"ref": "$f"},
    )
    out = execute_graph(graph, USERS)
    assert out.status == "ok"
    # 1 application for the filter node itself + 2 per element (chain length).
    assert out.node_evaluations == 1 + 2 * len(USERS)
    assert out.output == [USERS[0], USERS[2]]


def test_filter_chain_respects_evaluation_budget():
    from verge.runtime import ExecutionLimits

    graph = _graph(
        [
            _filter_node(
                "f",
                {
                    "ops": [
                        {"op": "map.get", "config": {"key": "v"}},
                        {"op": "compare.gt", "config": {"b": 0}},
                    ]
                },
            )
        ],
        {"ref": "$f"},
    )
    # 10 elements x 2 ops + 1 node = 21 applications needed; a budget of 10
    # must fire mid-chain through the shared evaluation choke point.
    outcome = execute_graph(
        graph, [{"v": 1}] * 10, limits=ExecutionLimits(max_node_evaluations=10)
    )
    assert outcome.status == "error"
    assert "budget" in outcome.error


# --- feature 3: logic.case -------------------------------------------------------


def test_logic_case_three_way_threshold_mapping():
    assert evaluate_op("logic.case", {"value": 95}, GRADES_CONFIG) == "high"
    assert evaluate_op("logic.case", {"value": 65}, GRADES_CONFIG) == "medium"
    assert evaluate_op("logic.case", {"value": 30}, GRADES_CONFIG) == "low"


def test_logic_case_boundary_values_match_inclusively():
    config = dict(GRADES_CONFIG)
    assert evaluate_op("logic.case", {"value": 80}, config) == "high"
    assert evaluate_op("logic.case", {"value": 79}, config) == "medium"
    assert evaluate_op("logic.case", {"value": 50}, config) == "medium"
    assert evaluate_op("logic.case", {"value": 49}, config) == "low"


def test_logic_case_first_match_wins_in_list_order():
    config = {"cases": [{"gte": 50, "then": "first"}, {"gte": 80, "then": "second"}]}
    # 90 satisfies both cases; the FIRST in list order wins.
    assert evaluate_op("logic.case", {"value": 90}, config) == "first"


def test_logic_case_empty_cases_returns_default():
    assert (
        evaluate_op("logic.case", {"value": 100}, {"cases": [], "default": "fallback"})
        == "fallback"
    )
    assert evaluate_op("logic.case", {"value": 100}, {"cases": []}) is None


def test_logic_case_non_number_value_fails_open_to_default():
    for value in ("95", True, False, None, [90], {"gte": 90}):
        assert evaluate_op("logic.case", {"value": value}, GRADES_CONFIG) == "low"
    assert (
        evaluate_op("logic.case", {"value": "95"}, {"cases": [{"gte": 1, "then": "x"}]})
        is None
    )


def test_logic_case_no_match_returns_default_then_none():
    assert evaluate_op("logic.case", {"value": 10}, GRADES_CONFIG) == "low"
    assert (
        evaluate_op("logic.case", {"value": 10}, {"cases": [{"gte": 50, "then": "m"}]})
        is None
    )


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"cases": "not-a-list"},
        {"cases": 5},
        {"cases": [5]},
        {"cases": [{"gte": 80}]},
        {"cases": [{"then": "x"}]},
        {"cases": [{"gte": True, "then": "x"}]},
        {"cases": [{"gte": "80", "then": "x"}]},
        {"cases": [{"gte": 80, "then": "x", "extra": 1}]},
        {"cases": [{"gte": 80, "then": "x"}], "surprise": 1},
    ],
    ids=[
        "no-cases",
        "cases-string",
        "cases-number",
        "case-not-object",
        "missing-then",
        "missing-gte",
        "gte-boolean",
        "gte-string",
        "unknown-case-field",
        "unknown-config-field",
    ],
)
def test_logic_case_malformed_config_is_config_error(config):
    with pytest.raises(OpError) as ei:
        evaluate_op("logic.case", {"value": 90}, config)
    assert ei.value.kind == "config"


def test_logic_case_is_deterministic():
    for _ in range(3):
        assert evaluate_op("logic.case", {"value": 77}, GRADES_CONFIG) == "medium"
        assert evaluate_op("logic.case", {"value": 80}, GRADES_CONFIG) == "high"


def test_logic_case_then_and_default_accept_any_json_values():
    config = {"cases": [{"gte": 1, "then": [1, {"a": None}]}], "default": {"x": 1}}
    assert evaluate_op("logic.case", {"value": 5}, config) == [1, {"a": None}]
    assert evaluate_op("logic.case", {"value": 0}, config) == {"x": 1}


# --- combined: the D3 conditional scenario end-to-end ----------------------------


def _d3_graph():
    return {
        "ir_version": "1.0.0",
        "opset_version": "1.2.0",
        "nodes": [
            {
                "node_id": "scores",
                "op": "map.get",
                "inputs": {"map": {"ref": "input"}, "key": "scores"},
            },
            {
                "node_id": "grades",
                "op": "list.map",
                "inputs": {"l": {"ref": "$scores"}},
                "config": {"ops": [{"op": "logic.case", "config": dict(GRADES_CONFIG)}]},
            },
        ],
        "output_binding": {"grades": {"ref": "$grades"}},
    }


def test_d3_scenario_map_chain_with_logic_case_end_to_end():
    out = execute_graph(_d3_graph(), {"scores": [95, 72, 48, 80, 50, 10]})
    assert out.status == "ok"
    assert out.output == {
        "grades": ["high", "medium", "low", "high", "medium", "low"]
    }
    # map.get node (1) + list.map node (1) + 6 element applications
    assert out.node_evaluations == 2 + 6


def test_combined_filter_chain_then_logic_case_grades():
    graph = {
        "ir_version": "1.0.0",
        "opset_version": "1.2.0",
        "nodes": [
            {
                "node_id": "rows",
                "op": "map.get",
                "inputs": {"map": {"ref": "input"}, "key": "rows"},
            },
            {
                "node_id": "passing",
                "op": "list.filter",
                "inputs": {"l": {"ref": "$rows"}},
                "config": {
                    "ops": [
                        {"op": "map.get", "config": {"key": "score"}},
                        {"op": "compare.gt", "config": {"b": 50}},
                    ]
                },
            },
            {
                "node_id": "grades",
                "op": "list.map",
                "inputs": {"l": {"ref": "$passing"}},
                "config": {
                    "ops": [
                        {"op": "map.get", "config": {"key": "score"}},
                        {"op": "logic.case", "config": dict(GRADES_CONFIG)},
                    ]
                },
            },
        ],
        "output_binding": {"grades": {"ref": "$grades"}},
    }
    rows = [{"score": 95}, {"score": 72}, {"score": 48}, {"score": 50}]
    out = execute_graph(graph, {"rows": rows})
    assert out.status == "ok"
    assert out.output == {"grades": ["high", "medium"]}
    # rows(1) + filter node(1) + 4 elements x 2 ops + map node(1) + 2 x 2 ops
    assert out.node_evaluations == 1 + 1 + 8 + 1 + 4


def test_v12_graphs_are_deterministic():
    first = execute_graph(_d3_graph(), {"scores": [95, 48]})
    second = execute_graph(_d3_graph(), {"scores": [95, 48]})
    assert (first.status, first.output, first.error, first.node_evaluations) == (
        second.status,
        second.output,
        second.error,
        second.node_evaluations,
    )


# --- interpreter pin honesty (structural, before any evaluation) -----------------


def test_interpreter_executes_1_2_0_pinned_graphs():
    out = execute_graph(_d3_graph(), {"scores": [95]})
    assert out.status == "ok"
    assert out.output == {"grades": ["high"]}


def test_interpreter_rejects_filter_chain_below_1_2_0_pins():
    config = {
        "ops": [
            {"op": "map.get", "config": {"key": "score"}},
            {"op": "compare.gt", "config": {"b": 50}},
        ]
    }
    for pin in ("1.0.0", "1.1.0"):
        graph = _graph([_filter_node("f", config)], {"ref": "$f"}, pin)
        out = execute_graph(graph, [{"score": 95}])
        assert out.status == "error", pin
        assert "1.2.0" in out.error, pin
        assert out.node_evaluations == 0, pin


def test_interpreter_rejects_logic_case_below_1_2_0_pins():
    for pin in ("1.0.0", "1.1.0"):
        graph = _graph(
            [
                {
                    "node_id": "c",
                    "op": "logic.case",
                    "inputs": {"value": {"ref": "input"}},
                    "config": {"cases": [{"gte": 80, "then": "high"}]},
                }
            ],
            {"ref": "$c"},
            pin,
        )
        out = execute_graph(graph, 95)
        assert out.status == "error", pin
        assert "1.2.0" in out.error, pin


def test_interpreter_rejects_logic_case_chain_entry_below_1_2_0_pin():
    """One level into chain entries: a logic.case stage inside a map chain
    is still a v1.2.0 feature and must not run under an older pin."""
    graph = _graph(
        [
            _map_node(
                "m",
                {
                    "ops": [
                        {"op": "logic.case", "config": {"cases": [{"gte": 1, "then": "x"}]}}
                    ]
                },
            )
        ],
        {"ref": "$m"},
        "1.1.0",
    )
    out = execute_graph(graph, [5])
    assert out.status == "error"
    assert "1.2.0" in out.error


def test_interpreter_rejects_map_chain_on_1_0_0_pin_compat_fence():
    graph = _graph([_map_node("m", {"ops": ["string.trim"]})], {"ref": "$m"}, "1.0.0")
    out = execute_graph(graph, ["x"])
    assert out.status == "error"
    assert "1.1.0" in out.error


def test_interpreter_still_runs_older_pinned_graphs_compat_fence():
    v100 = _graph([_map_node("m", {"op": "string.trim"})], {"ref": "$m"}, "1.0.0")
    assert execute_graph(v100, [" x "]).output == ["x"]
    v110 = _graph(
        [_map_node("m", {"ops": ["string.trim", "string.to_lower"]})],
        {"ref": "$m"},
        "1.1.0",
    )
    assert execute_graph(v110, [" X "]).output == ["x"]
