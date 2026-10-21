"""TDD — closed pure-op opset v1.0.0 (verge.runtime.opset).

Red-first discipline: observed failing (collection error — module absent)
before verge.runtime.opset existed.

Covers: every op happy path, one failure path per error class (type
mismatch, division by zero, missing key, inhomogeneous sort, filter
non-boolean predicate), signature introspection, higher-order config
rules, and the never-raises-anything-but-OpError contract.
"""

import pytest

pytestmark = pytest.mark.unit

from verge.hashing import canonical_json
from verge.runtime.opset import (
    OPSET_VERSION,
    OpError,
    evaluate_op,
    list_ops,
    op_signature,
)

EXPECTED_OPS = {
    # string (12)
    "string.to_lower", "string.to_upper", "string.trim", "string.split",
    "string.join", "string.replace", "string.slice", "string.length",
    "string.concat", "string.contains", "string.starts_with",
    "string.ends_with",
    # number (12)
    "number.add", "number.subtract", "number.multiply", "number.divide",
    "number.modulo", "number.negate", "number.abs", "number.floor",
    "number.ceil", "number.round", "number.min", "number.max",
    # compare (6)
    "compare.eq", "compare.ne", "compare.lt", "compare.le", "compare.gt",
    "compare.ge",
    # logic (4)
    "logic.and", "logic.or", "logic.not", "logic.select", "logic.case",
    # list (11)
    "list.length", "list.map", "list.filter", "list.concat", "list.reverse",
    "list.sort", "list.slice", "list.contains", "list.distinct",
    "list.flatten", "list.sum",
    # map (6)
    "map.get", "map.keys", "map.values", "map.size", "map.has_key",
    "map.merge",
    # core (1)
    "core.identity",
}

# (op, inputs, config, expected) — one happy path per op in the registry.
HAPPY_CASES = [
    ("string.to_lower", {"value": "MiXeD Case"}, {}, "mixed case"),
    ("string.to_upper", {"value": "MiXeD Case"}, {}, "MIXED CASE"),
    ("string.trim", {"value": "  padded \t\n"}, {}, "padded"),
    ("string.split", {"value": "a,b,,c", "separator": ","}, {}, ["a", "b", "", "c"]),
    ("string.join", {"list": ["a", "b", "c"], "separator": "-"}, {}, "a-b-c"),
    ("string.replace", {"value": "banana", "old": "na", "new": "x"}, {}, "baxx"),
    ("string.slice", {"value": "hello world", "start": 6, "end": 11}, {}, "world"),
    ("string.length", {"value": "hello"}, {}, 5),
    ("string.concat", {"a": "foo", "b": "bar"}, {}, "foobar"),
    ("string.contains", {"value": "hello", "needle": "ell"}, {}, True),
    ("string.starts_with", {"value": "hello", "prefix": "he"}, {}, True),
    ("string.ends_with", {"value": "hello", "suffix": "lo"}, {}, True),
    ("number.add", {"a": 2, "b": 3}, {}, 5),
    ("number.subtract", {"a": 5, "b": 3}, {}, 2),
    ("number.multiply", {"a": 4, "b": 2.5}, {}, 10.0),
    ("number.divide", {"a": 7, "b": 2}, {}, 3.5),
    ("number.modulo", {"a": 7, "b": 3}, {}, 1),
    ("number.negate", {"a": 5}, {}, -5),
    ("number.abs", {"a": -2.5}, {}, 2.5),
    ("number.floor", {"a": 2.7}, {}, 2),
    ("number.ceil", {"a": 2.1}, {}, 3),
    ("number.round", {"a": 2.6}, {}, 3),
    ("number.min", {"a": 3, "b": 1}, {}, 1),
    ("number.max", {"a": 3, "b": 1}, {}, 3),
    ("compare.eq", {"a": [1, 2], "b": [1, 2]}, {}, True),
    ("compare.ne", {"a": 1, "b": 2}, {}, True),
    ("compare.lt", {"a": 1, "b": 2}, {}, True),
    ("compare.le", {"a": 2, "b": 2}, {}, True),
    ("compare.gt", {"a": 3, "b": 2}, {}, True),
    ("compare.ge", {"a": 2, "b": 2}, {}, True),
    ("logic.and", {"a": True, "b": True}, {}, True),
    ("logic.or", {"a": False, "b": True}, {}, True),
    ("logic.not", {"a": False}, {}, True),
    ("logic.select", {"condition": False, "then": "x", "else": "y"}, {}, "y"),
    ("list.length", {"l": [1, 2, 3]}, {}, 3),
    ("list.map", {"l": [1, 2]}, {"op": "number.negate"}, [-1, -2]),
    ("list.filter", {"l": [1, 2, 3, 4]}, {"op": "compare.lt", "config": {"b": 3}}, [1, 2]),
    ("list.concat", {"a": [1], "b": [2, 3]}, {}, [1, 2, 3]),
    ("list.reverse", {"l": [1, 2, 3]}, {}, [3, 2, 1]),
    ("list.sort", {"l": [3, 1, 2]}, {}, [1, 2, 3]),
    ("list.slice", {"l": [1, 2, 3, 4, 5], "start": 1, "end": 3}, {}, [2, 3]),
    ("list.contains", {"l": [1, 2], "item": 2}, {}, True),
    ("list.distinct", {"l": [1, 2, 1, 3, 2]}, {}, [1, 2, 3]),
    ("list.flatten", {"l": [1, [2, 3], [4]]}, {}, [1, 2, 3, 4]),
    ("list.sum", {"l": [1, 2, 3.5]}, {}, 6.5),
    ("map.get", {"map": {"a": 1}, "key": "a"}, {}, 1),
    ("map.keys", {"map": {"b": 2, "a": 1}}, {}, ["b", "a"]),
    ("map.values", {"map": {"b": 2, "a": 1}}, {}, [2, 1]),
    ("map.size", {"map": {"a": 1, "b": 2}}, {}, 2),
    ("map.has_key", {"map": {"a": 1}, "key": "a"}, {}, True),
    ("map.merge", {"a": {"x": 1, "y": 1}, "b": {"y": 2, "z": 3}}, {}, {"x": 1, "y": 2, "z": 3}),
    ("core.identity", {"value": {"nested": [1]}}, {}, {"nested": [1]}),
]


# --- registry surface -------------------------------------------------------


def test_opset_version_is_pinned():
    assert OPSET_VERSION == "1.0.0"


def test_list_ops_is_the_exact_closed_registry():
    ops = list_ops()
    assert set(ops) == EXPECTED_OPS
    assert len(ops) == 53  # 52 + logic.case (v1.2)
    assert ops == sorted(ops)  # deterministic order, independent of construction


def test_op_signature_shapes():
    assert op_signature("string.to_lower") == {"inputs": {"value": "string"}, "output": "string"}
    assert op_signature("number.divide") == {"inputs": {"a": "number", "b": "number"}, "output": "number"}
    assert op_signature("compare.eq") == {"inputs": {"a": "any", "b": "any"}, "output": "boolean"}
    assert op_signature("logic.select") == {
        "inputs": {"condition": "boolean", "then": "any", "else": "any"},
        "output": "any",
    }
    assert op_signature("map.get") == {"inputs": {"map": "map", "key": "string"}, "output": "any"}
    assert op_signature("list.map") == {"inputs": {"l": "list"}, "output": "list", "higher_order": True}
    assert op_signature("list.filter") == {"inputs": {"l": "list"}, "output": "list", "higher_order": True}
    assert op_signature("core.identity") == {"inputs": {"value": "any"}, "output": "any"}
    flagged = {op for op in list_ops() if op_signature(op).get("higher_order")}
    assert flagged == {"list.map", "list.filter"}


def test_op_signature_unknown_op_raises_keyerror():
    with pytest.raises(KeyError):
        op_signature("string.nonexistent")


def test_op_signature_returns_defensive_copy():
    sig = op_signature("string.to_lower")
    sig["inputs"]["value"] = "corrupted"
    sig["output"] = "corrupted"
    assert op_signature("string.to_lower") == {"inputs": {"value": "string"}, "output": "string"}


def test_operror_is_valueerror_with_class_and_message():
    err = OpError("division_by_zero", "number.divide: divisor is zero")
    assert isinstance(err, ValueError)
    assert err.kind == "division_by_zero"
    assert err.message == "number.divide: divisor is zero"
    assert str(err) == "division_by_zero: number.divide: divisor is zero"


# --- happy paths ------------------------------------------------------------


@pytest.mark.parametrize(
    ("op", "inputs", "config", "expected"),
    HAPPY_CASES,
    ids=[case[0] for case in HAPPY_CASES],
)
def test_op_happy_path(op, inputs, config, expected):
    assert evaluate_op(op, inputs, config) == expected


# --- failure classes --------------------------------------------------------


def test_type_mismatch_class():
    with pytest.raises(OpError) as ei:
        evaluate_op("string.to_lower", {"value": 42}, {})
    assert ei.value.kind == "type_mismatch"
    assert "string.to_lower" in str(ei.value)


def test_boolean_is_not_a_number():
    with pytest.raises(OpError):
        evaluate_op("number.add", {"a": True, "b": 1}, {})


@pytest.mark.parametrize("op", ["number.divide", "number.modulo"])
@pytest.mark.parametrize("zero", [0, 0.0, -0.0])
def test_division_by_zero_class(op, zero):
    with pytest.raises(OpError) as ei:
        evaluate_op(op, {"a": 7, "b": zero}, {})
    assert ei.value.kind == "division_by_zero"


def test_missing_key_class():
    with pytest.raises(OpError) as ei:
        evaluate_op("map.get", {"map": {"a": 1}, "key": "b"}, {})
    assert ei.value.kind == "missing_key"
    # configured default rescues a missing key (presence, not truthiness)
    assert evaluate_op("map.get", {"map": {"a": 1}, "key": "b"}, {"default": "fallback"}) == "fallback"
    assert evaluate_op("map.get", {"map": {}, "key": "b"}, {"default": None}) is None


def test_inhomogeneous_sort_class():
    with pytest.raises(OpError) as ei:
        evaluate_op("list.sort", {"l": [1, "a", 2]}, {})
    assert ei.value.kind == "inhomogeneous_sort"
    with pytest.raises(OpError):  # booleans are not numbers
        evaluate_op("list.sort", {"l": [1, True]}, {})
    # stability: equal elements keep their relative order (1.0 before 1)
    result = evaluate_op("list.sort", {"l": [2, 1.0, 1, 3]}, {})
    assert canonical_json(result) == canonical_json([1.0, 1, 2, 3])


def test_filter_non_boolean_class():
    with pytest.raises(OpError) as ei:
        evaluate_op("list.filter", {"l": [1, 2]}, {"op": "core.identity"})
    assert ei.value.kind == "non_boolean_predicate"


def test_missing_port_class():
    with pytest.raises(OpError) as ei:
        evaluate_op("string.to_lower", {}, {})
    assert ei.value.kind == "missing_port"


def test_unknown_port_class():
    with pytest.raises(OpError) as ei:
        evaluate_op("string.to_lower", {"value": "x", "extra": 1}, {})
    assert ei.value.kind == "unknown_port"


def test_unknown_op_class():
    with pytest.raises(OpError) as ei:
        evaluate_op("string.nonexistent", {"value": "x"}, {})
    assert ei.value.kind == "unknown_op"


_WRONG_FOR_TYPE = {
    "string": 123,
    "number": "not-a-number",
    "boolean": 1,
    "list": {"not": "a list"},
    "map": ["not", "a map"],
}


@pytest.mark.parametrize("op", sorted(EXPECTED_OPS))
def test_bad_inputs_raise_only_operror(op):
    """For any bad input values the ONLY exception type is OpError."""
    sig = op_signature(op)
    inputs = {
        port: _WRONG_FOR_TYPE[expected]
        for port, expected in sig["inputs"].items()
        if expected in _WRONG_FOR_TYPE
    }
    if not inputs:  # all-any ports: force canonicalization failure instead
        # core.identity is total by design (any -> any); every other all-any
        # op (compare.eq/ne, logic.select) rejects non-JSON values.
        if op == "core.identity":
            pytest.skip("core.identity accepts any value by design")
        inputs = {port: object() for port in sig["inputs"]}
    with pytest.raises(OpError):
        evaluate_op(op, inputs, {})


@pytest.mark.parametrize("op", sorted(EXPECTED_OPS))
def test_missing_ports_raise_only_operror(op):
    with pytest.raises(OpError):
        evaluate_op(op, {}, {})


@pytest.mark.parametrize("op", sorted(EXPECTED_OPS))
def test_non_dict_inputs_and_config_raise_only_operror(op):
    with pytest.raises(OpError):
        evaluate_op(op, "not-a-dict", {})
    with pytest.raises(OpError):
        evaluate_op(op, {}, "not-a-dict")


# --- semantics details ------------------------------------------------------


def test_compare_eq_uses_canonical_json_equality():
    assert evaluate_op("compare.eq", {"a": 1, "b": 1}) is True
    assert evaluate_op("compare.eq", {"a": 1, "b": 1.0}) is False
    assert evaluate_op("compare.eq", {"a": 1, "b": True}) is False
    assert evaluate_op("compare.eq", {"a": [1, {"x": 2}], "b": [1, {"x": 2}]}) is True
    assert evaluate_op("compare.eq", {"a": {"x": 1, "y": 2}, "b": {"y": 2, "x": 1}}) is True
    assert evaluate_op("compare.ne", {"a": 1, "b": 1.0}) is True
    assert evaluate_op("compare.ne", {"a": 1, "b": 1}) is False


def test_compare_ordering_requires_numbers_or_same_type_strings():
    assert evaluate_op("compare.lt", {"a": "apple", "b": "banana"}) is True
    assert evaluate_op("compare.gt", {"a": 3, "b": 2.5}) is True
    for op in ("compare.lt", "compare.le", "compare.gt", "compare.ge"):
        with pytest.raises(OpError):
            evaluate_op(op, {"a": 1, "b": "a"}, {})
        with pytest.raises(OpError):  # booleans are not numbers
            evaluate_op(op, {"a": True, "b": False}, {})


def test_string_slice_python_semantics():
    assert evaluate_op("string.slice", {"value": "hello", "start": 1, "end": 3}, {}) == "el"
    assert evaluate_op("string.slice", {"value": "hello", "start": -4, "end": -1}, {}) == "ell"
    assert evaluate_op("string.slice", {"value": "hello", "start": 2, "end": 99}, {}) == "llo"
    # integral floats coerce; non-integral indices are rejected
    assert evaluate_op("string.slice", {"value": "hello", "start": 1.0, "end": 3.0}, {}) == "el"
    with pytest.raises(OpError):
        evaluate_op("string.slice", {"value": "hello", "start": 1.5, "end": 3}, {})


def test_list_slice_python_semantics():
    assert evaluate_op("list.slice", {"l": [1, 2, 3, 4, 5], "start": 1, "end": 3}, {}) == [2, 3]
    assert evaluate_op("list.slice", {"l": [1, 2, 3], "start": -2, "end": 9}, {}) == [2, 3]
    with pytest.raises(OpError):
        evaluate_op("list.slice", {"l": [1], "start": 0.5, "end": 1}, {})


def test_string_split_empty_separator_rejected():
    with pytest.raises(OpError):
        evaluate_op("string.split", {"value": "abc", "separator": ""}, {})


def test_string_join_rejects_non_string_elements():
    with pytest.raises(OpError):
        evaluate_op("string.join", {"list": ["a", 1], "separator": "-"}, {})


def test_number_round_is_deterministic_bankers_rounding():
    assert evaluate_op("number.round", {"a": 2.5}, {}) == 2
    assert evaluate_op("number.round", {"a": 3.5}, {}) == 4
    assert evaluate_op("number.round", {"a": 2.4}, {}) == 2


def test_number_overflow_to_nonfinite_is_rejected():
    with pytest.raises(OpError) as ei:
        evaluate_op("number.multiply", {"a": 1e308, "b": 10}, {})
    assert ei.value.kind == "invalid_value"
    with pytest.raises(OpError):
        evaluate_op("number.divide", {"a": 1e308, "b": 1e-308}, {})


def test_list_sum_requires_numbers():
    assert evaluate_op("list.sum", {"l": []}, {}) == 0
    assert evaluate_op("list.sum", {"l": [1, 2, 3.5]}, {}) == 6.5
    with pytest.raises(OpError):
        evaluate_op("list.sum", {"l": [1, "2"]}, {})
    with pytest.raises(OpError):
        evaluate_op("list.sum", {"l": [True]}, {})


def test_list_distinct_first_occurrence_canonical_equality():
    result = evaluate_op("list.distinct", {"l": [1, 1.0, 1, 2, {"a": 1}, {"a": 1}]}, {})
    assert canonical_json(result) == canonical_json([1, 1.0, 2, {"a": 1}])


def test_list_contains_uses_canonical_equality():
    assert evaluate_op("list.contains", {"l": [1, 2], "item": 2.0}, {}) is False
    assert evaluate_op("list.contains", {"l": [{"a": 1}], "item": {"a": 1}}, {}) is True


def test_list_flatten_is_exactly_one_level():
    assert evaluate_op("list.flatten", {"l": [1, [2, [3]], "x"]}, {}) == [1, 2, [3], "x"]
    assert evaluate_op("list.flatten", {"l": [1, 2]}, {}) == [1, 2]


def test_map_helpers_and_merge():
    assert evaluate_op("map.merge", {"a": {"x": 1, "y": 1}, "b": {"y": 2, "z": 3}}, {}) == {"x": 1, "y": 2, "z": 3}
    assert evaluate_op("map.keys", {"map": {"b": 2, "a": 1}}, {}) == ["b", "a"]
    assert evaluate_op("map.values", {"map": {"b": 2, "a": 1}}, {}) == [2, 1]
    assert evaluate_op("map.size", {"map": {"a": 1}}, {}) == 1
    assert evaluate_op("map.has_key", {"map": {"a": 1}, "key": "z"}, {}) is False


def test_logic_select_returns_the_chosen_branch():
    assert evaluate_op("logic.select", {"condition": True, "then": 1, "else": 2}, {}) == 1
    assert evaluate_op("logic.select", {"condition": False, "then": 1, "else": 2}, {}) == 2


def test_core_identity_passthrough():
    value = {"deep": [1, {"x": None}]}
    assert evaluate_op("core.identity", {"value": value}, {}) is value


def test_repeated_evaluation_is_deterministic():
    for _ in range(3):
        distinct = evaluate_op("list.distinct", {"l": [3, 1, 2, 1, 3]}, {})
        assert evaluate_op("list.sort", {"l": distinct}, {}) == [1, 2, 3]


# --- higher-order ops -------------------------------------------------------


def test_list_map_binds_extra_ports_from_config():
    assert evaluate_op("list.map", {"l": [1, 2]}, {"op": "number.add", "config": {"b": 10}}) == [11, 12]
    rows = [{"name": "a"}, {"name": "b"}]
    got = evaluate_op("list.map", {"l": rows}, {"op": "map.get", "config": {"key": "name", "default": "?"}})
    assert got == ["a", "b"]


def test_list_map_nests():
    result = evaluate_op("list.map", {"l": [[1, 2], [3]]}, {"op": "list.map", "config": {"op": "number.negate"}})
    assert result == [[-1, -2], [-3]]


def test_list_filter_keeps_elements_matching_predicate():
    assert evaluate_op("list.filter", {"l": [1, 2, 3, 4]}, {"op": "compare.gt", "config": {"b": 2}}) == [3, 4]
    assert evaluate_op("list.filter", {"l": [True, False]}, {"op": "logic.not"}) == [False]


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"op": 123},
        {"op": "string.trim", "extra": 1},
        {"op": "core.nonexistent"},
        {"op": "string.trim", "config": "not-an-object"},
        {"op": "string.trim", "config": {"value": "conflicts with element port"}},
    ],
)
def test_higher_order_config_errors(config):
    with pytest.raises(OpError) as ei:
        evaluate_op("list.map", {"l": [1]}, config)
    assert ei.value.kind in {"config", "unknown_op"}


def test_list_map_accepts_list_port_alias_from_contract_example():
    # contracts/examples/graph.valid.json binds the port as "list"; the
    # canonical v1.0.0 signature name is "l". Both must work.
    assert evaluate_op("list.map", {"list": [1, 2]}, {"op": "number.negate"}) == [-1, -2]
    assert evaluate_op("list.filter", {"list": [1, 2, 3]}, {"op": "compare.gt", "config": {"b": 1}}) == [2, 3]
    with pytest.raises(OpError) as ei:  # providing both is a conflict
        evaluate_op("list.map", {"l": [1], "list": [2]}, {"op": "core.identity"})
    assert ei.value.kind == "unknown_port"
