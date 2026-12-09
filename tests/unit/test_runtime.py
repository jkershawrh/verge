"""TDD — sandboxed deterministic interpreter and execution records.

Red-first discipline: observed failing (collection error — module absent)
before verge.runtime.interpreter / verge.runtime.records existed.

Covers: golden graph from the contract example, structural pre-validation
(unknown op, dangling ref, cycle, unknown port, malformed shapes), lazy
evaluation, eager logic.select, memoization, budget exhaustion, timeout
during a large list.map, output size guard, determinism, input path
references, literal port values, output binding forms, execution-record
construction against the verge.execution-record contract, and a source
scan proving the runtime contains no dynamic code execution or I/O.
"""

import copy
import inspect
import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from verge.hashing import digest_json
from verge.runtime.interpreter import ExecutionLimits, ExecutionOutcome, execute_graph
from verge.runtime.opset import OPSET_VERSION
from verge.runtime.records import build_execution_record

REPO = Path(__file__).resolve().parents[2]
GOLDEN_GRAPH_PATH = REPO / "contracts" / "examples" / "graph.valid.json"
GOLDEN_INPUT = {"emails": ["  Alice@Example.COM ", "bob@example.com"]}
GOLDEN_OUTPUT = {"normalized": ["alice@example.com", "bob@example.com"]}


def _graph(nodes, output_binding):
    return {
        "ir_version": "1.0.0",
        "opset_version": OPSET_VERSION,
        "nodes": nodes,
        "output_binding": output_binding,
    }


def _golden_graph():
    return json.loads(GOLDEN_GRAPH_PATH.read_text())


def _assert_error_outcome(outcome):
    assert outcome.status == "error"
    assert outcome.output is None
    assert isinstance(outcome.error, str) and outcome.error


# --- golden graph -----------------------------------------------------------


def test_golden_graph_from_contract_example():
    outcome = execute_graph(_golden_graph(), GOLDEN_INPUT)
    assert isinstance(outcome, ExecutionOutcome)
    assert outcome.status == "ok"
    assert outcome.output == GOLDEN_OUTPUT
    assert outcome.error is None
    # map.get(1) + list.map node(1)+2 elements + list.map node(1)+2 elements
    assert outcome.node_evaluations == 7
    assert isinstance(outcome.duration_ms, float)
    assert outcome.duration_ms >= 0.0


# --- structural pre-validation ---------------------------------------------


def test_structural_unknown_op_is_error_not_raise():
    graph = _graph([{"node_id": "n0", "op": "string.sha256", "inputs": {"value": "x"}}], {"ref": "$n0"})
    outcome = execute_graph(graph, None)
    _assert_error_outcome(outcome)
    assert "unknown op" in outcome.error
    assert outcome.node_evaluations == 0


def test_structural_dangling_ref_is_error():
    graph = _graph(
        [{"node_id": "n0", "op": "core.identity", "inputs": {"value": {"ref": "$n9"}}}],
        {"ref": "$n0"},
    )
    outcome = execute_graph(graph, None)
    _assert_error_outcome(outcome)
    assert "dangling" in outcome.error


def test_structural_cycle_is_error():
    graph = _graph(
        [
            {"node_id": "n0", "op": "core.identity", "inputs": {"value": {"ref": "$n1"}}},
            {"node_id": "n1", "op": "core.identity", "inputs": {"value": {"ref": "$n0"}}},
        ],
        {"ref": "$n0"},
    )
    outcome = execute_graph(graph, None)
    _assert_error_outcome(outcome)
    assert "cycle" in outcome.error


def test_structural_self_cycle_is_error():
    graph = _graph(
        [{"node_id": "n0", "op": "core.identity", "inputs": {"value": {"ref": "$n0"}}}],
        {"ref": "$n0"},
    )
    outcome = execute_graph(graph, None)
    _assert_error_outcome(outcome)
    assert "cycle" in outcome.error


def test_structural_unknown_port_is_error():
    graph = _graph(
        [{"node_id": "n0", "op": "string.to_lower", "inputs": {"valeu": "x"}}],
        {"ref": "$n0"},
    )
    outcome = execute_graph(graph, None)
    _assert_error_outcome(outcome)
    assert "unknown port" in outcome.error


def test_opset_version_mismatch_is_error():
    graph = _graph([{"node_id": "n0", "op": "core.identity", "inputs": {"value": 1}}], {"ref": "$n0"})
    graph["opset_version"] = "0.9.0"
    outcome = execute_graph(graph, None)
    _assert_error_outcome(outcome)
    assert "opset" in outcome.error


@pytest.mark.parametrize(
    "graph",
    [
        None,
        "not-an-object",
        [],
        {},
        {"ir_version": "1.0.0", "opset_version": OPSET_VERSION, "nodes": "nope", "output_binding": None},
        {"ir_version": "2.0.0", "opset_version": OPSET_VERSION, "nodes": [], "output_binding": None},
        {"ir_version": "1.0.0", "opset_version": OPSET_VERSION, "nodes": ["not-a-node"], "output_binding": None},
        {"ir_version": "1.0.0", "opset_version": OPSET_VERSION,
         "nodes": [{"node_id": "BadId", "op": "core.identity", "inputs": {"value": 1}}],
         "output_binding": None},
        {"ir_version": "1.0.0", "opset_version": OPSET_VERSION,
         "nodes": [
             {"node_id": "n0", "op": "core.identity", "inputs": {"value": 1}},
             {"node_id": "n0", "op": "core.identity", "inputs": {"value": 1}},
         ],
         "output_binding": None},
        {"ir_version": "1.0.0", "opset_version": OPSET_VERSION,
         "nodes": [{"node_id": "n0", "op": "core.identity", "inputs": "not-an-object"}],
         "output_binding": None},
        {"ir_version": "1.0.0", "opset_version": OPSET_VERSION,
         "nodes": [{"node_id": "n0", "op": "core.identity", "inputs": {"value": 1}, "config": "nope"}],
         "output_binding": None},
        {"ir_version": "1.0.0", "opset_version": OPSET_VERSION,
         "nodes": [{"node_id": "n0", "op": "core.identity", "inputs": {"value": {"weird": 1}}}],
         "output_binding": None},
        {"ir_version": "1.0.0", "opset_version": OPSET_VERSION,
         "nodes": [{"node_id": "n0", "op": "core.identity", "inputs": {"value": {"ref": "input..x"}}}],
         "output_binding": None},
        {"ir_version": "1.0.0", "opset_version": OPSET_VERSION,
         "nodes": [], "output_binding": {"nested": {"ref": "$missing"}}},
    ],
)
def test_malformed_graphs_are_rejected_not_raised(graph):
    outcome = execute_graph(graph, {"anything": 1})
    _assert_error_outcome(outcome)
    assert outcome.node_evaluations == 0


# --- evaluation semantics ---------------------------------------------------


def test_unreferenced_failing_node_is_lazily_skipped():
    graph = _graph(
        [
            {"node_id": "ok", "op": "string.to_upper", "inputs": {"value": "fine"}},
            {"node_id": "bad", "op": "number.divide", "inputs": {"a": 1, "b": 0}},
        ],
        {"ref": "$ok"},
    )
    outcome = execute_graph(graph, None)
    assert outcome.status == "ok"
    assert outcome.output == "FINE"
    assert outcome.node_evaluations == 1


def test_select_is_eager_both_branches_evaluated_first():
    graph = _graph(
        [
            {"node_id": "yes", "op": "string.to_upper", "inputs": {"value": "kept"}},
            {"node_id": "boom", "op": "number.divide", "inputs": {"a": 1, "b": 0}},
            {"node_id": "pick", "op": "logic.select",
             "inputs": {"condition": True, "then": {"ref": "$yes"}, "else": {"ref": "$boom"}}},
        ],
        {"ref": "$pick"},
    )
    outcome = execute_graph(graph, None)
    assert outcome.status == "error"
    assert outcome.output is None
    assert "division_by_zero" in outcome.error
    assert "boom" in outcome.error
    # both branch nodes evaluated; select itself never got to run
    assert outcome.node_evaluations == 2


def test_node_referenced_twice_evaluates_once():
    graph = _graph(
        [
            {"node_id": "n0", "op": "string.to_upper", "inputs": {"value": "ab"}},
            {"node_id": "n1", "op": "string.concat", "inputs": {"a": {"ref": "$n0"}, "b": {"ref": "$n0"}}},
        ],
        {"ref": "$n1"},
    )
    outcome = execute_graph(graph, None)
    assert outcome.status == "ok"
    assert outcome.output == "ABAB"
    assert outcome.node_evaluations == 2


def test_nested_list_map_counts_every_element_application():
    graph = _graph(
        [
            {"node_id": "n0", "op": "core.identity", "inputs": {"value": {"ref": "input"}}},
            {"node_id": "n1", "op": "list.map", "inputs": {"l": {"ref": "$n0"}},
             "config": {"op": "list.map", "config": {"op": "number.negate"}}},
        ],
        {"ref": "$n1"},
    )
    outcome = execute_graph(graph, [[1, 2], [3]])
    assert outcome.status == "ok"
    assert outcome.output == [[-1, -2], [-3]]
    # n0(1) + n1 node(1) + inner list.map per outer element(2) + elements(3)
    assert outcome.node_evaluations == 7


def test_op_errors_carry_node_context():
    graph = _graph(
        [{"node_id": "trimmer", "op": "string.trim", "inputs": {"value": {"ref": "input.num"}}}],
        {"ref": "$trimmer"},
    )
    outcome = execute_graph(graph, {"num": 5})
    _assert_error_outcome(outcome)
    assert "trimmer" in outcome.error
    assert "type_mismatch" in outcome.error


# --- resource limits --------------------------------------------------------


def test_node_evaluation_budget_exhaustion_is_error_not_crash():
    graph = _graph(
        [
            {"node_id": "n0", "op": "core.identity", "inputs": {"value": {"ref": "input"}}},
            {"node_id": "n1", "op": "list.map", "inputs": {"l": {"ref": "$n0"}},
             "config": {"op": "core.identity"}},
        ],
        {"ref": "$n1"},
    )
    limits = ExecutionLimits(max_node_evaluations=10, timeout_ms=60_000.0, max_output_bytes=1_000_000)
    outcome = execute_graph(graph, list(range(50)), limits)
    assert outcome.status == "error"
    assert outcome.output is None
    assert "budget" in outcome.error
    assert outcome.node_evaluations == 10


def test_timeout_fires_during_large_map():
    graph = _graph(
        [
            {"node_id": "n0", "op": "core.identity", "inputs": {"value": {"ref": "input"}}},
            {"node_id": "n1", "op": "list.map", "inputs": {"l": {"ref": "$n0"}},
             "config": {"op": "core.identity"}},
        ],
        {"ref": "$n1"},
    )
    # This test pins the WALL-CLOCK timeout, so the per-value list cap
    # (R-18, default max_list_len=100_000) is explicitly raised to admit
    # the deliberately oversized 200k-element input; the timeout then
    # fires mid-loop exactly as before the hardening. Not a weakening —
    # the list cap has its own dedicated pins in test_runtime_resource_caps.
    limits = ExecutionLimits(
        max_node_evaluations=100_000_000, timeout_ms=5.0, max_output_bytes=10_000_000,
        max_list_len=1_000_000,
    )
    outcome = execute_graph(graph, list(range(200_000)), limits)
    assert outcome.status == "timeout"
    assert outcome.output is None
    assert "timeout" in outcome.error
    # fired mid-loop, not after completing all 200k element applications
    assert 1 <= outcome.node_evaluations < 200_002


def test_output_size_guard():
    graph = _graph(
        [{"node_id": "n0", "op": "core.identity", "inputs": {"value": {"ref": "input"}}}],
        {"ref": "$n0"},
    )
    too_big = execute_graph(graph, "x" * 17, ExecutionLimits(max_output_bytes=18))
    _assert_error_outcome(too_big)
    assert "output too large" in too_big.error
    # exactly at the limit passes: canonical JSON of "x"*16 is 18 bytes
    at_limit = execute_graph(graph, "x" * 16, ExecutionLimits(max_output_bytes=18))
    assert at_limit.status == "ok"
    assert at_limit.output == "x" * 16


def test_unserializable_output_is_error_not_crash():
    graph = _graph(
        [{"node_id": "n0", "op": "core.identity", "inputs": {"value": {"ref": "input"}}}],
        {"ref": "$n0"},
    )
    outcome = execute_graph(graph, object())
    _assert_error_outcome(outcome)


# --- determinism ------------------------------------------------------------


def test_same_run_twice_produces_identical_computational_outcome():
    first = execute_graph(_golden_graph(), GOLDEN_INPUT)
    second = execute_graph(_golden_graph(), GOLDEN_INPUT)
    # duration_ms is wall-clock telemetry (timeout measurement only) and is
    # excluded by design; it never influences any computational field.
    assert (first.status, first.output, first.error, first.node_evaluations) == (
        second.status, second.output, second.error, second.node_evaluations,
    )
    assert first.duration_ms >= 0.0
    assert second.duration_ms >= 0.0


def test_deterministic_composite_graph():
    graph = _graph(
        [
            {"node_id": "n0", "op": "list.sort", "inputs": {"l": {"ref": "input.nums"}}},
            {"node_id": "n1", "op": "list.distinct", "inputs": {"l": {"ref": "$n0"}}},
        ],
        {"sorted": {"ref": "$n0"}, "unique": {"ref": "$n1"}},
    )
    value = {"nums": [3, 1, 2, 2, 1]}
    outcomes = [execute_graph(copy.deepcopy(graph), copy.deepcopy(value)) for _ in range(2)]
    for outcome in outcomes:
        assert outcome.status == "ok"
        assert outcome.output == {"sorted": [1, 1, 2, 2, 3], "unique": [1, 2, 3]}
    assert (outcomes[0].output, outcomes[0].node_evaluations, outcomes[0].error) == (
        outcomes[1].output, outcomes[1].node_evaluations, outcomes[1].error,
    )


# --- references, literals, bindings ----------------------------------------


def test_input_path_references():
    graph = _graph(
        [{"node_id": "n0", "op": "core.identity", "inputs": {"value": {"ref": "input.emails.1"}}}],
        {"ref": "$n0"},
    )
    outcome = execute_graph(graph, {"emails": ["a@x.com", "b@x.com"]})
    assert outcome.status == "ok"
    assert outcome.output == "b@x.com"


def test_input_path_negative_list_index():
    graph = _graph(
        [{"node_id": "n0", "op": "core.identity", "inputs": {"value": {"ref": "input.emails.-1"}}}],
        {"ref": "$n0"},
    )
    outcome = execute_graph(graph, {"emails": ["a@x.com", "b@x.com"]})
    assert outcome.status == "ok"
    assert outcome.output == "b@x.com"


def test_input_path_into_nested_structure():
    graph = _graph(
        [{"node_id": "n0", "op": "core.identity", "inputs": {"value": {"ref": "input.users.0.name"}}}],
        {"ref": "$n0"},
    )
    outcome = execute_graph(graph, {"users": [{"name": "ada"}]})
    assert outcome.status == "ok"
    assert outcome.output == "ada"


@pytest.mark.parametrize(
    ("ref", "value"),
    [
        ("input.missing", {}),
        ("input.emails.5", {"emails": ["a"]}),
        ("input.emails.x", {"emails": ["a"]}),
        ("input.emails.1_0", {"emails": ["a", "b"]}),
        ("input.name.0", {"name": "scalar"}),
    ],
)
def test_unresolvable_input_paths_are_errors(ref, value):
    graph = _graph(
        [{"node_id": "n0", "op": "core.identity", "inputs": {"value": {"ref": ref}}}],
        {"ref": "$n0"},
    )
    outcome = execute_graph(graph, value)
    _assert_error_outcome(outcome)


def test_literal_port_values():
    graph = _graph(
        [
            {"node_id": "n0", "op": "list.length", "inputs": {"l": {"literal": [1, 2, 3]}}},
            {"node_id": "n1", "op": "number.add", "inputs": {"a": {"ref": "$n0"}, "b": 10}},
        ],
        {"ref": "$n1"},
    )
    outcome = execute_graph(graph, None)
    assert outcome.status == "ok"
    assert outcome.output == 13


def test_output_binding_forms():
    graph = _graph(
        [{"node_id": "n0", "op": "number.add", "inputs": {"a": 2, "b": 3}}],
        {
            "list": [{"ref": "$n0"}],
            "map": {"five": {"ref": "$n0"}},
            "scalar": 42,
            "whole": {"ref": "input"},
        },
    )
    outcome = execute_graph(graph, {"in": 1})
    assert outcome.status == "ok"
    assert outcome.output == {"list": [5], "map": {"five": 5}, "scalar": 42, "whole": {"in": 1}}


# --- misc interpreter behavior ---------------------------------------------


def test_default_limits_match_specification():
    limits = ExecutionLimits()
    assert limits.max_node_evaluations == 10_000
    assert limits.timeout_ms == 1000.0
    assert limits.max_output_bytes == 1_000_000


def test_default_limits_used_when_none():
    assert execute_graph(_golden_graph(), GOLDEN_INPUT, None).status == "ok"


def test_execute_graph_does_not_mutate_the_graph():
    graph = _golden_graph()
    snapshot = copy.deepcopy(graph)
    execute_graph(graph, GOLDEN_INPUT)
    assert graph == snapshot


# --- safety: closed pure-op source invariant --------------------------------


def test_runtime_sources_contain_no_dynamic_execution_or_io():
    import verge.runtime
    import verge.runtime.interpreter
    import verge.runtime.opset
    import verge.runtime.records

    modules = [
        verge.runtime,
        verge.runtime.opset,
        verge.runtime.interpreter,
        verge.runtime.records,
    ]
    forbidden = ["eval(", "exec(", "__import__", "subprocess", "socket", "open("]
    for module in modules:
        source = inspect.getsource(module)
        for needle in forbidden:
            assert needle not in source, (
                f"{module.__name__} source contains forbidden substring {needle!r}"
            )


# --- execution records ------------------------------------------------------


def _record_kwargs(outcome, **overrides):
    kwargs = dict(
        outcome=outcome,
        capability_id="ab" * 32,
        graph_ref="cd" * 32,
        task_digest="ef" * 32,
        input_value=GOLDEN_INPUT,
        runtime_backend="python-interpreter@1",
        cost={"llm_calls": 0, "llm_tokens_in": 0, "llm_tokens_out": 0, "cpu_ms": 0.25},
        executed_at="2026-10-21T00:00:00Z",
    )
    kwargs.update(overrides)
    return kwargs


def test_build_execution_record_ok_validates_against_contract():
    from verge.contracts import validate

    outcome = execute_graph(_golden_graph(), GOLDEN_INPUT)
    record = build_execution_record(**_record_kwargs(outcome))
    validate(record, "verge.execution-record")
    assert record["status"] == "ok"
    assert record["output_digest"] == digest_json(GOLDEN_OUTPUT)
    assert record["input_digest"] == digest_json(GOLDEN_INPUT)
    assert record["error"] is None
    assert record["runtime"] == {"backend": "python-interpreter@1", "opset_version": "1.0.0"}
    assert set(record) == {
        "execution_id", "capability_id", "graph_ref", "task_digest",
        "input_digest", "output_digest", "status", "error", "duration_ms",
        "cost", "runtime", "executed_at",
    }


def test_execution_id_is_digest_of_record_body_without_execution_id():
    outcome = execute_graph(_golden_graph(), GOLDEN_INPUT)
    record = build_execution_record(**_record_kwargs(outcome))
    body = {k: v for k, v in record.items() if k != "execution_id"}
    assert record["execution_id"] == digest_json(body)


def test_build_execution_record_error_and_timeout_statuses():
    from verge.contracts import validate

    failing = _graph(
        [{"node_id": "n0", "op": "number.divide", "inputs": {"a": 1, "b": 0}}],
        {"ref": "$n0"},
    )
    err_outcome = execute_graph(failing, None)
    assert err_outcome.status == "error"
    record = build_execution_record(**_record_kwargs(err_outcome))
    assert record["output_digest"] is None
    assert record["error"] == err_outcome.error
    validate(record, "verge.execution-record")

    big_map = _graph(
        [
            {"node_id": "n0", "op": "core.identity", "inputs": {"value": {"ref": "input"}}},
            {"node_id": "n1", "op": "list.map", "inputs": {"l": {"ref": "$n0"}},
             "config": {"op": "core.identity"}},
        ],
        {"ref": "$n1"},
    )
    # max_list_len raised for the same reason as in
    # test_timeout_fires_during_large_map: this pins the timeout status
    # path for execution records, and the 200k input is deliberately
    # oversized relative to the R-18 default list cap.
    limits = ExecutionLimits(
        max_node_evaluations=100_000_000, timeout_ms=5.0, max_output_bytes=10_000_000,
        max_list_len=1_000_000,
    )
    timeout_outcome = execute_graph(big_map, list(range(200_000)), limits)
    assert timeout_outcome.status == "timeout"
    record2 = build_execution_record(**_record_kwargs(timeout_outcome))
    assert record2["output_digest"] is None
    validate(record2, "verge.execution-record")


def test_build_execution_record_allows_rejected_status():
    from verge.contracts import validate

    outcome = ExecutionOutcome(
        status="rejected", output=None, error="capability revoked",
        node_evaluations=0, duration_ms=0.0,
    )
    record = build_execution_record(**_record_kwargs(outcome))
    validate(record, "verge.execution-record")
    assert record["status"] == "rejected"
    assert record["output_digest"] is None


@pytest.mark.parametrize(
    "bad_cost",
    [
        {"llm_tokens_in": 0, "llm_tokens_out": 0, "cpu_ms": 0},
        {"llm_calls": -1, "llm_tokens_in": 0, "llm_tokens_out": 0, "cpu_ms": 0},
        {"llm_calls": True, "llm_tokens_in": 0, "llm_tokens_out": 0, "cpu_ms": 0},
        {"llm_calls": 1.5, "llm_tokens_in": 0, "llm_tokens_out": 0, "cpu_ms": 0},
        {"llm_calls": 0, "llm_tokens_in": 0, "llm_tokens_out": 0, "cpu_ms": -1},
        {"llm_calls": 0, "llm_tokens_in": 0, "llm_tokens_out": 0, "cpu_ms": float("nan")},
        {"llm_calls": 0, "llm_tokens_in": 0, "llm_tokens_out": 0, "cpu_ms": 0, "surprise": 1},
        {"llm_calls": 0, "llm_tokens_in": 0, "llm_tokens_out": 0, "cpu_ms": 0, "usd_estimate": -0.5},
        "not-a-dict",
    ],
)
def test_build_execution_record_rejects_invalid_cost(bad_cost):
    outcome = ExecutionOutcome(status="ok", output=1, error=None, node_evaluations=1, duration_ms=0.1)
    with pytest.raises(ValueError):
        build_execution_record(**_record_kwargs(outcome, cost=bad_cost))


def test_build_execution_record_accepts_optional_usd_estimate():
    outcome = ExecutionOutcome(status="ok", output=1, error=None, node_evaluations=1, duration_ms=0.1)
    cost = {"llm_calls": 0, "llm_tokens_in": 0, "llm_tokens_out": 0, "cpu_ms": 1, "usd_estimate": 0.0}
    record = build_execution_record(**_record_kwargs(outcome, cost=cost))
    assert record["cost"]["usd_estimate"] == 0.0


def test_build_execution_record_argument_validation():
    outcome = ExecutionOutcome(status="ok", output=1, error=None, node_evaluations=1, duration_ms=0.1)
    with pytest.raises(ValueError):
        build_execution_record(**_record_kwargs(outcome, capability_id="not-hex"))
    with pytest.raises(ValueError):
        build_execution_record(**_record_kwargs(outcome, graph_ref="xyz"))
    with pytest.raises(ValueError):
        build_execution_record(**_record_kwargs(outcome, task_digest="short"))
    with pytest.raises(ValueError):
        build_execution_record(**_record_kwargs(outcome, runtime_backend=""))
    with pytest.raises(ValueError):
        build_execution_record(**_record_kwargs(outcome, executed_at=42))
    ok = build_execution_record(**_record_kwargs(outcome, task_digest=None))
    assert ok["task_digest"] is None


def test_build_execution_record_is_deterministic():
    outcome = execute_graph(_golden_graph(), GOLDEN_INPUT)
    first = build_execution_record(**_record_kwargs(outcome))
    second = build_execution_record(**_record_kwargs(outcome))
    assert first == second
