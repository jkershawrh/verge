"""TDD — trace-to-graph compiler (verge.compiler).

Red-first discipline: every test below was written and observed failing
before ``verge.compiler`` existed, then driven green.

Public API under test:
- ``verge.compiler.compile_trace(trace, *, opset_signatures=None,
  opset_version="1.0.0") -> dict`` — validate the trace against the
  ``verge.trace`` contract, convert steps to nodes (step_id -> node_id, refs
  carry over, output_binding carries over), validate the graph (raising
  ``ValueError`` carrying the error list on failure) and return the
  CANONICALIZED graph.
- ``verge.compiler.compile_trace_with_errors(trace, *, opset_signatures=None,
  opset_version="1.0.0") -> tuple[dict | None, list[str]]`` — non-raising.

The E1 mechanism is asserted for real: two backends emitting different trace
documents (different ids, different step order, an extra dead step, an empty
``config: {}`` spelling, different cost/model metadata) compile to the SAME
canonical graph and therefore the SAME digest.
"""

import copy
import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
GOLDEN_TRACE = json.loads(
    (REPO / "contracts" / "examples" / "trace.valid.json").read_text()
)

OPSET = {
    "map.get": {"inputs": {"map": "map", "key": "string"}, "output": "any"},
    "list.map": {"inputs": {"list": "list"}, "output": "list"},
    "list.filter": {"inputs": {"list": "list"}, "output": "list"},
    "string.trim": {"inputs": {"value": "string"}, "output": "string"},
    "string.to_lower": {"inputs": {"value": "string"}, "output": "string"},
    "string.eq": {"inputs": {"left": "string", "right": "string"}, "output": "boolean"},
    "math.add": {"inputs": {"left": "number", "right": "number"}, "output": "number"},
    "any.echo": {"inputs": {"value": "any"}, "output": "any"},
}


def _trace(steps, output_binding):
    return {
        "trace_id": "d" * 64,
        "model": {"identity": "simulated:test@0.1.0", "kind": "simulated"},
        "task_digest": "e" * 64,
        "steps": steps,
        "output_binding": output_binding,
        "created_at": "2026-10-21T00:00:00Z",
    }


# Two backends solving the same task. Same capability, different trace
# documents: different step ids, different step order, backend B carries a
# dead step, an empty config spelling and different metadata.
BACKEND_A = _trace(
    [
        {
            "step_id": "s0",
            "op": "map.get",
            "inputs": {"map": {"ref": "input"}, "key": "emails"},
            "produces": "emails",
        },
        {
            "step_id": "s1",
            "op": "list.map",
            "inputs": {"list": {"ref": "$s0"}},
            "config": {"op": "string.trim"},
        },
        {
            "step_id": "s2",
            "op": "list.map",
            "inputs": {"list": {"ref": "$s1"}},
            "config": {"op": "string.to_lower"},
        },
    ],
    {"normalized": {"ref": "$s2"}},
)

BACKEND_B = _trace(
    [
        # listed out of dependency order on purpose
        {
            "step_id": "case_fold",
            "op": "list.map",
            "inputs": {"list": {"ref": "$trimmer"}},
            "config": {"op": "string.to_lower"},
        },
        {
            "step_id": "fetch_emails",
            "op": "map.get",
            "inputs": {"map": {"ref": "input"}, "key": "emails"},
            "config": {},
            "produces": "emails",
        },
        # dead step: nothing reachable references it — must be pruned
        {
            "step_id": "unused_step",
            "op": "string.trim",
            "inputs": {"value": "dead value"},
            "produces": "nothing",
        },
        {
            "step_id": "trimmer",
            "op": "list.map",
            "inputs": {"list": {"ref": "$fetch_emails"}},
            "config": {"op": "string.trim"},
        },
    ],
    {"normalized": {"ref": "$case_fold"}},
)
BACKEND_B["trace_id"] = "c" * 64
BACKEND_B["model"] = {"identity": "simulated:beta@2.0.0", "kind": "simulated"}
BACKEND_B["cost"] = {"llm_calls": 2, "llm_tokens_in": 900, "llm_tokens_out": 210}
BACKEND_B["created_at"] = "2026-10-21T01:00:00Z"


# ---------------------------------------------------------------------------
# golden path
# ---------------------------------------------------------------------------


def test_compile_golden_trace():
    from verge.compiler import compile_trace
    from verge.ir import validate_graph

    graph = compile_trace(GOLDEN_TRACE, opset_signatures=OPSET)
    assert [n["node_id"] for n in graph["nodes"]] == ["n0", "n1"]
    assert graph["nodes"][0]["op"] == "map.get"
    assert graph["nodes"][0]["inputs"] == {"map": {"ref": "input"}, "key": "emails"}
    assert graph["nodes"][1]["op"] == "list.map"
    assert graph["nodes"][1]["config"] == {"op": "string.trim"}
    assert graph["output_binding"] == {"ref": "$n1"}
    assert graph["ir_version"] == "1.0.0"
    assert graph["opset_version"] == "1.2.0"  # defaults to current runtime version
    # the compiled result must itself be a valid graph
    assert validate_graph(graph, opset_signatures=OPSET) == []


def test_compiled_result_is_already_canonical():
    from verge.compiler import compile_trace
    from verge.ir import canonicalize_graph, graph_digest

    graph = compile_trace(GOLDEN_TRACE, opset_signatures=OPSET)
    assert canonicalize_graph(graph) == graph
    assert graph_digest(graph) == graph_digest(compile_trace(GOLDEN_TRACE))


def test_compile_does_not_mutate_trace():
    from verge.compiler import compile_trace

    trace = copy.deepcopy(GOLDEN_TRACE)
    snapshot = copy.deepcopy(trace)
    compile_trace(trace, opset_signatures=OPSET)
    assert trace == snapshot


def test_compile_drops_trace_only_fields_and_normalizes_empty_config():
    from verge.compiler import compile_trace

    trace = _trace(
        [
            {
                "step_id": "s0",
                "op": "map.get",
                "inputs": {"map": {"ref": "input"}, "key": "emails"},
                "config": {},
                "produces": "emails",
            },
            {
                "step_id": "s1",
                "op": "list.map",
                "inputs": {"list": {"ref": "$s0"}},
                "config": {"op": "string.trim"},
                "produces": "trimmed",
            },
        ],
        {"ref": "$s1"},
    )
    graph = compile_trace(trace, opset_signatures=OPSET)
    assert set(graph["nodes"][0].keys()) == {"node_id", "op", "inputs"}
    assert "config" in graph["nodes"][1]
    assert "produces" not in graph["nodes"][1]


def test_compile_step_referencing_later_declared_step():
    from verge.compiler import compile_trace

    trace = _trace(
        [
            {"step_id": "later", "op": "string.trim", "inputs": {"value": {"ref": "$earlier"}}},
            {"step_id": "earlier", "op": "any.echo", "inputs": {"value": {"ref": "input.text"}}},
        ],
        {"ref": "$later"},
    )
    graph = compile_trace(trace, opset_signatures=OPSET)
    # dependency order, not declaration order
    assert [n["node_id"] for n in graph["nodes"]] == ["n0", "n1"]
    assert graph["nodes"][0]["op"] == "any.echo"
    assert graph["nodes"][1]["inputs"] == {"value": {"ref": "$n0"}}


def test_default_opset_version_and_custom():
    from verge.compiler import compile_trace

    assert compile_trace(GOLDEN_TRACE)["opset_version"] == "1.2.0"  # current default
    assert compile_trace(GOLDEN_TRACE, opset_version="9.9.9")["opset_version"] == "9.9.9"


# ---------------------------------------------------------------------------
# E1 mechanism: two backends, one capability digest
# ---------------------------------------------------------------------------


def test_two_backends_compile_to_identical_digest():
    from verge.compiler import compile_trace
    from verge.ir import graph_digest, validate_graph

    assert BACKEND_A != BACKEND_B  # genuinely different trace documents

    graph_a = compile_trace(BACKEND_A, opset_signatures=OPSET)
    graph_b = compile_trace(BACKEND_B, opset_signatures=OPSET)

    # both valid, identical canonical graphs, identical digests
    assert validate_graph(graph_a, opset_signatures=OPSET) == []
    assert validate_graph(graph_b, opset_signatures=OPSET) == []
    assert graph_a == graph_b
    assert graph_digest(graph_a) == graph_digest(graph_b)

    # the dead step is pruned, not compiled in
    assert [n["op"] for n in graph_b["nodes"]] == ["map.get", "list.map", "list.map"]
    assert graph_b["output_binding"] == {"normalized": {"ref": "$n2"}}


# ---------------------------------------------------------------------------
# failure paths
# ---------------------------------------------------------------------------


def test_compile_raises_on_dangling_step_ref():
    from verge.compiler import compile_trace

    trace = _trace(
        [{"step_id": "s0", "op": "string.trim", "inputs": {"value": "x"}}],
        {"ref": "$s9"},
    )
    with pytest.raises(ValueError) as excinfo:
        compile_trace(trace, opset_signatures=OPSET)
    assert "$s9" in str(excinfo.value)


def test_compile_with_errors_dangling_returns_errors():
    from verge.compiler import compile_trace_with_errors

    trace = _trace(
        [{"step_id": "s0", "op": "string.trim", "inputs": {"value": "x"}}],
        {"ref": "$s9"},
    )
    graph, errors = compile_trace_with_errors(trace, opset_signatures=OPSET)
    assert graph is None
    assert errors
    assert any("$s9" in e for e in errors)


def test_compile_rejects_trace_contract_violation():
    from verge.compiler import compile_trace, compile_trace_with_errors

    bad = copy.deepcopy(GOLDEN_TRACE)
    del bad["trace_id"]
    with pytest.raises(ValueError, match="trace contract violation"):
        compile_trace(bad)
    graph, errors = compile_trace_with_errors(bad)
    assert graph is None
    assert any("trace contract violation" in e for e in errors)


def test_compile_missing_output_binding_reported():
    from verge.compiler import compile_trace, compile_trace_with_errors

    trace = _trace(
        [{"step_id": "s0", "op": "string.trim", "inputs": {"value": "x"}}],
        {"ref": "$s0"},
    )
    del trace["output_binding"]  # optional in the trace contract
    with pytest.raises(ValueError, match="output_binding"):
        compile_trace(trace)
    graph, errors = compile_trace_with_errors(trace)
    assert graph is None
    assert any("output_binding" in e for e in errors)


def test_compile_cycle_in_steps_raises():
    from verge.compiler import compile_trace

    trace = _trace(
        [
            {"step_id": "s0", "op": "string.trim", "inputs": {"value": {"ref": "$s1"}}},
            {"step_id": "s1", "op": "string.trim", "inputs": {"value": {"ref": "$s0"}}},
        ],
        {"ref": "$s0"},
    )
    with pytest.raises(ValueError, match="cycle"):
        compile_trace(trace)


def test_compile_unknown_op_with_signatures_raises():
    from verge.compiler import compile_trace

    trace = _trace(
        [{"step_id": "s0", "op": "string.reverse", "inputs": {"value": "x"}}],
        {"ref": "$s0"},
    )
    with pytest.raises(ValueError, match="unknown op 'string.reverse'"):
        compile_trace(trace, opset_signatures=OPSET)


def test_compile_unknown_op_without_signatures_succeeds():
    from verge.compiler import compile_trace

    trace = _trace(
        [{"step_id": "s0", "op": "string.reverse", "inputs": {"value": "x"}}],
        {"ref": "$s0"},
    )
    graph = compile_trace(trace)
    assert graph["nodes"][0]["op"] == "string.reverse"


def test_compile_port_mismatch_raises():
    from verge.compiler import compile_trace

    trace = _trace(
        [{"step_id": "s0", "op": "string.trim", "inputs": {"vale": "x"}}],
        {"ref": "$s0"},
    )
    with pytest.raises(ValueError, match="missing input port 'value'"):
        compile_trace(trace, opset_signatures=OPSET)


def test_compile_filter_non_boolean_element_reported():
    from verge.compiler import compile_trace

    trace = _trace(
        [
            {
                "step_id": "s0",
                "op": "list.filter",
                "inputs": {"list": {"ref": "input.emails"}},
                "config": {"op": "string.trim"},
            }
        ],
        {"ref": "$s0"},
    )
    with pytest.raises(ValueError, match="boolean"):
        compile_trace(trace, opset_signatures=OPSET)


def test_compile_with_errors_success():
    from verge.compiler import compile_trace_with_errors

    graph, errors = compile_trace_with_errors(GOLDEN_TRACE, opset_signatures=OPSET)
    assert graph is not None
    assert errors == []
    assert graph["output_binding"] == {"ref": "$n1"}
