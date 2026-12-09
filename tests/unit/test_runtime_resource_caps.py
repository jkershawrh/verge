"""TDD — runtime resource hardening (R-18): per-value operand/result caps,
cumulative allocation budget, and regression pins for the two MEASURED
adversarial blowups.

Red-first discipline: every behavior test in this module was observed
failing against the pre-hardening runtime — the adversarial structures
completed with status='ok' (or raised TypeError on the new limit fields)
where a fast, typed ``resource_limit`` failure is now required. The two
pins marked "control" are boundary controls that pass before AND after by
design: they pin what the caps must NOT reject, so tightening a cap below
them fails a test rather than silently narrowing the sandbox.

Evidence being pinned (experiments/adversarial/results/sandbox_resources.json):

- Attack K: 13 chained string concats of a 64 KiB literal allocated ~756 MiB
  in 14 op applications behind a 9-byte final output (string.length); the
  1 MiB output guard never saw an intermediate.
- Attack L: a single number.multiply on two 5M-digit ints ran 8.26 s inside
  one op application against a 1000 ms wall-clock limit (the timeout fires
  only BETWEEN applications); chained squarings keep every checked op fast
  while growth is unbounded.

Post-hardening contract under test:

- B1: per-value caps (max_int_bits, max_string_bytes, max_list_len) are
  enforced at the opset's single evaluation choke point on every op
  OPERAND (before application) and RESULT (immediately after), raising
  typed ``OpError(kind='resource_limit', ...)`` surfaced by the
  interpreter as status='error' exactly like op-count exhaustion.
- B2: a cumulative allocation budget (max_total_output_bytes) accounts the
  approximate deep size of every memoized node result once and fails with
  a typed error when the total is exceeded.
- B4 honesty: caps reject executions; they never change the value of an
  admitted one. Legal values at the engine's task-input ceilings must
  keep flowing (the control tests).
"""

import time

import pytest

pytestmark = pytest.mark.unit

from verge.runtime import opset
from verge.runtime.interpreter import ExecutionLimits, execute_graph
from verge.runtime.opset import OpError

DEFAULT_MAX_INT_BITS = 20_000
DEFAULT_MAX_STRING_BYTES = 1_000_000
DEFAULT_MAX_LIST_LEN = 100_000
DEFAULT_MAX_TOTAL_OUTPUT_BYTES = 64 * 1024 * 1024


def _graph(nodes, output_binding):
    return {
        "ir_version": "1.0.0",
        "opset_version": "1.0.0",
        "nodes": nodes,
        "output_binding": output_binding,
    }


# --- B1: defaults and fail-closed configuration ------------------------------


def test_default_caps_match_hardening_specification():
    limits = ExecutionLimits()
    assert limits.max_int_bits == DEFAULT_MAX_INT_BITS
    assert limits.max_string_bytes == DEFAULT_MAX_STRING_BYTES
    assert limits.max_list_len == DEFAULT_MAX_LIST_LEN
    assert limits.max_total_output_bytes == DEFAULT_MAX_TOTAL_OUTPUT_BYTES


@pytest.mark.parametrize(
    "field,value",
    [
        ("max_int_bits", -1),
        ("max_string_bytes", -1),
        ("max_list_len", -1),
        ("max_total_output_bytes", -1),
        ("max_node_evaluations", -1),
        ("max_output_bytes", -1),
        ("timeout_ms", -1.0),
        ("max_int_bits", 1.5),  # count-like caps are integers, not floats
        ("max_list_len", 100.0),
        ("max_int_bits", True),  # booleans are not integers here
        ("timeout_ms", float("nan")),  # NaN compares False > any limit: fail-open hole
        ("timeout_ms", float("inf")),
    ],
)
def test_fail_closed_rejects_nonsense_limits(field, value):
    with pytest.raises(ValueError):
        ExecutionLimits(**{field: value})


def test_zero_caps_are_valid_but_reject_everything():
    """Zero is a coherent (utterly restrictive) cap, not nonsense."""
    limits = ExecutionLimits(max_string_bytes=0)
    graph = _graph(
        [{"node_id": "n0", "op": "core.identity", "inputs": {"value": "x"}}],
        {"ref": "$n0"},
    )
    outcome = execute_graph(graph, None, limits)
    assert outcome.status == "error"
    assert "resource_limit" in outcome.error


# --- B1: int cap (attack L structure) -----------------------------------------


def test_huge_int_literal_operand_rejected_before_application():
    """A 20_001-bit literal operand is rejected without applying the op —
    pre-hardening this multiplied fine (result 0)."""
    graph = _graph(
        [{"node_id": "n0", "op": "number.multiply",
          "inputs": {"a": {"literal": 2 ** (DEFAULT_MAX_INT_BITS + 1)}, "b": 0}}],
        {"ref": "$n0"},
    )
    outcome = execute_graph(graph, None)
    assert outcome.status == "error"
    assert outcome.output is None
    assert "resource_limit" in outcome.error
    assert "max_int_bits" in outcome.error


def test_int_squaring_chain_fails_fast_with_typed_error():
    """Attack L, scaled: chained number.multiply squarings of a legal-size
    int input (14_000 bits ≈ 4,214 decimal digits — inside the engine's
    4,300-digit task-input ceiling). Pre-hardening the chain grew without
    bound (the measured single-op overrun was 8.26 s); it must now stop at
    the FIRST application whose result exceeds the cap."""
    bits = 14_000
    value = 2 ** bits
    nodes = [
        {"node_id": "m0", "op": "number.multiply",
         "inputs": {"a": {"ref": "input.n"}, "b": {"ref": "input.n"}}},
    ]
    for i in range(1, 8):
        nodes.append({
            "node_id": f"m{i}", "op": "number.multiply",
            "inputs": {"a": {"ref": f"$m{i - 1}"}, "b": {"ref": f"$m{i - 1}"}},
        })
    graph = _graph(nodes, {"ref": "$m7"})

    started = time.perf_counter()
    outcome = execute_graph(graph, {"n": value})
    elapsed = time.perf_counter() - started

    assert outcome.status == "error", outcome.error
    assert outcome.output is None
    assert "resource_limit" in outcome.error
    assert "max_int_bits" in outcome.error
    assert "m0" in outcome.error  # attributed to the first offending node
    # m0's result (28_000 bits) breaches the cap; the other 7 never run.
    assert outcome.node_evaluations == 1
    # Wall-time bound far below the measured 8.26 s single-op overrun.
    assert elapsed < 1.0, f"huge-int chain took {elapsed:.2f}s to fail closed"


# --- B1: string cap (attack K structure) ---------------------------------------


def _amplify_graph(doublings: int, *, with_length_output: bool):
    """Attack K structure: chained string.replace quadruplings starting from
    a small literal. Pre-hardening the intermediates grew past every guard
    (the measured run reached ~756 MiB in 14 applications behind a 9-byte
    output); scaled here so old code still grows past the 1 MiB cap."""
    first = 1024
    literal = "A" * first
    nodes = [
        {"node_id": "r0", "op": "string.replace",
         "inputs": {"value": {"literal": literal}, "old": "A", "new": "AAAA"}},
    ]
    for i in range(1, doublings):
        nodes.append({
            "node_id": f"r{i}", "op": "string.replace",
            "inputs": {"value": {"ref": f"$r{i - 1}"}, "old": "A", "new": "AAAA"},
        })
    if with_length_output:
        # The measured shape: a tiny final output (the LENGTH) so the 1 MiB
        # output guard never sees the amplified intermediates.
        nodes.append({"node_id": "slen", "op": "string.length",
                      "inputs": {"value": {"ref": f"$r{doublings - 1}"}}})
        return _graph(nodes, {"ref": "$slen"})
    return _graph(nodes, {"ref": f"$r{doublings - 1}"})


def test_string_amplification_chain_behind_small_output_fails_closed():
    graph = _amplify_graph(6, with_length_output=True)
    started = time.perf_counter()
    outcome = execute_graph(graph, None)
    elapsed = time.perf_counter() - started

    assert outcome.status == "error", outcome.error
    assert outcome.output is None
    assert "resource_limit" in outcome.error
    assert "max_string_bytes" in outcome.error
    # 1024 -> 4096 -> 16384 -> 65536 -> 262144 -> 1048576 bytes: r4's result
    # (1_048_576 bytes) breaches the 1_000_000-byte cap; growth stops at
    # r4's result check; the 6th replace and the length node never run.
    assert outcome.node_evaluations == 5
    assert "r4" in outcome.error
    assert elapsed < 1.0, f"amplification chain took {elapsed:.2f}s to fail closed"


def test_string_operand_above_cap_rejected_before_application():
    graph = _graph(
        [{"node_id": "n0", "op": "string.length",
          "inputs": {"value": {"literal": "x" * (DEFAULT_MAX_STRING_BYTES + 1)}}}],
        {"ref": "$n0"},
    )
    outcome = execute_graph(graph, None)
    assert outcome.status == "error"
    assert "resource_limit" in outcome.error
    assert "max_string_bytes" in outcome.error


# --- B1: list cap ---------------------------------------------------------------


def test_oversized_list_operand_rejected():
    graph = _graph(
        [{"node_id": "n0", "op": "list.length",
          "inputs": {"l": {"literal": [0] * (DEFAULT_MAX_LIST_LEN + 1)}}}],
        {"ref": "$n0"},
    )
    outcome = execute_graph(graph, None)
    assert outcome.status == "error"
    assert "resource_limit" in outcome.error
    assert "max_list_len" in outcome.error


def test_list_concat_growth_stops_at_list_len_cap():
    """Two legal 60k-element lists concatenate to 120k elements: the result
    cap (not the operand caps) must stop it."""
    graph = _graph(
        [{"node_id": "n0", "op": "list.concat",
          "inputs": {"a": {"literal": [0] * 60_000}, "b": {"literal": [0] * 60_000}}}],
        {"ref": "$n0"},
    )
    outcome = execute_graph(graph, None)
    assert outcome.status == "error"
    assert "resource_limit" in outcome.error
    assert "max_list_len" in outcome.error
    assert outcome.node_evaluations == 1


# --- B1: configurability --------------------------------------------------------


def test_caps_are_configurable_per_execution():
    # Int cap raised: a squaring chain that defaults reject now completes.
    # (The output is folded to a boolean: a 2^56_000-bit int itself cannot
    # pass the output guard's canonical JSON — CPython caps int->str
    # conversion at 4300 digits — which is unrelated to the caps.)
    value = 2 ** 14_000
    nodes = [
        {"node_id": "m0", "op": "number.multiply",
         "inputs": {"a": {"ref": "input.n"}, "b": {"ref": "input.n"}}},
        {"node_id": "m1", "op": "number.multiply",
         "inputs": {"a": {"ref": "$m0"}, "b": {"ref": "$m0"}}},
        {"node_id": "m2", "op": "compare.gt",
         "inputs": {"a": {"ref": "$m1"}, "b": {"literal": 2 ** 55_999}}},
    ]
    graph = _graph(nodes, {"ref": "$m2"})
    limits = ExecutionLimits(max_int_bits=1_000_000, timeout_ms=10_000.0)
    outcome = execute_graph(graph, {"n": value}, limits)
    assert outcome.status == "ok", outcome.error
    assert outcome.output is True  # (2**14000)**4 > 2**55999: chain completed

    # String cap tuned down to 2_000 bytes: a single quadrupling of a
    # 1024-byte literal (result 4096 bytes) is rejected by the result cap.
    tight = ExecutionLimits(max_string_bytes=2_000)
    small = _graph(
        [{"node_id": "r0", "op": "string.replace",
          "inputs": {"value": {"literal": "A" * 1024}, "old": "A", "new": "AAAA"}}],
        {"ref": "$r0"},
    )
    outcome = execute_graph(small, None, tight)
    assert outcome.status == "error"
    assert "max_string_bytes" in outcome.error

    # List cap raised: the 120k-element concat from the cap test is admitted.
    concat = _graph(
        [{"node_id": "n0", "op": "list.concat",
          "inputs": {"a": {"literal": [0] * 60_000}, "b": {"literal": [0] * 60_000}}}],
        {"ref": "$n0"},
    )
    outcome = execute_graph(concat, None, ExecutionLimits(max_list_len=200_000))
    assert outcome.status == "ok", outcome.error
    assert outcome.node_evaluations == 1


# --- B1: controls — what the caps must NOT reject --------------------------------


def test_control_legal_values_at_task_input_ceilings_pass():
    """Boundary control (passes before and after by design): values at the
    engine's task-input ceilings flow through unharmed — caps only reject
    executions, they never narrow legal inputs."""
    # 4,300 decimal digits ≈ 14,280 bits < max_int_bits 20_000.
    big_int = 10 ** 4_299  # exactly 4,300 digits
    assert len(str(big_int)) == 4_300
    graph = _graph(
        [{"node_id": "n0", "op": "number.add", "inputs": {"a": {"ref": "input.n"}, "b": 0}}],
        {"ref": "$n0"},
    )
    outcome = execute_graph(graph, {"n": big_int})
    assert outcome.status == "ok", outcome.error
    assert outcome.output == big_int

    # A string exactly at the cap (== is not >) and one byte below it.
    at_cap = _graph(
        [{"node_id": "n0", "op": "string.length",
          "inputs": {"value": {"literal": "x" * DEFAULT_MAX_STRING_BYTES}}}],
        {"ref": "$n0"},
    )
    outcome = execute_graph(at_cap, None)
    assert outcome.status == "ok", outcome.error
    assert outcome.output == DEFAULT_MAX_STRING_BYTES

    # A list exactly at the cap.
    at_list_cap = _graph(
        [{"node_id": "n0", "op": "list.length",
          "inputs": {"l": {"literal": [0] * DEFAULT_MAX_LIST_LEN}}}],
        {"ref": "$n0"},
    )
    outcome = execute_graph(at_list_cap, None)
    assert outcome.status == "ok", outcome.error
    assert outcome.output == DEFAULT_MAX_LIST_LEN


def test_control_public_evaluate_op_applies_no_caps():
    """Boundary control: the public single-op API stays pure — it applies no
    resource caps (caps exist only under execute_graph's limiter), so its
    contract is unchanged by the hardening."""
    from verge.runtime.opset import evaluate_op

    assert evaluate_op("number.multiply", {"a": 2 ** (DEFAULT_MAX_INT_BITS + 1), "b": 0}) == 0
    assert evaluate_op("string.concat", {"a": "x", "b": "y"}) == "xy"
    assert evaluate_op("list.length", {"l": [0] * (DEFAULT_MAX_LIST_LEN + 1)}) == DEFAULT_MAX_LIST_LEN + 1


# --- B2: cumulative allocation budget ----------------------------------------------


def test_cumulative_allocation_budget_is_typed_error():
    """Two individually-legal 600 KB nodes total ~1.2 MB: with a 1 MB
    cumulative budget the SECOND memoized result fails with the typed
    budget error (not a per-value cap, which each value satisfies)."""
    nodes = [
        {"node_id": "n0", "op": "string.to_upper",
         "inputs": {"value": {"literal": "a" * 600_000}}},
        {"node_id": "n1", "op": "string.to_upper",
         "inputs": {"value": {"literal": "b" * 600_000}}},
    ]
    graph = _graph(nodes, {"a": {"ref": "$n0"}, "b": {"ref": "$n1"}})
    limits = ExecutionLimits(max_total_output_bytes=1_000_000)
    outcome = execute_graph(graph, None, limits)
    assert outcome.status == "error", outcome.error
    assert outcome.output is None
    assert "resource_limit" in outcome.error
    assert "max_total_output_bytes" in outcome.error
    assert "n1" in outcome.error  # attributed to the node whose result tipped the total
    assert outcome.node_evaluations == 2


def test_cumulative_budget_admits_runs_within_budget():
    nodes = [
        {"node_id": f"n{i}", "op": "string.to_upper",
         "inputs": {"value": {"literal": chr(ord("a") + i) * 300_000}}}
        for i in range(3)
    ]
    graph = _graph(
        nodes,
        {"a": {"ref": "$n0"}, "b": {"ref": "$n1"}, "c": {"ref": "$n2"}},
    )
    limits = ExecutionLimits(max_total_output_bytes=1_000_000)
    outcome = execute_graph(graph, None, limits)
    assert outcome.status == "ok", outcome.error
    assert all(len(v) == 300_000 for v in outcome.output.values())


def test_cumulative_budget_counts_each_memoized_result_once():
    """A node referenced twice is evaluated (and accounted) ONCE: the same
    600 KB result bound to two output keys must fit a 700 KB budget."""
    graph = _graph(
        [{"node_id": "n0", "op": "string.to_upper",
          "inputs": {"value": {"literal": "a" * 600_000}}}],
        {"first": {"ref": "$n0"}, "second": {"ref": "$n0"}},
    )
    limits = ExecutionLimits(max_total_output_bytes=700_000, max_output_bytes=2_000_000)
    outcome = execute_graph(graph, None, limits)
    assert outcome.status == "ok", outcome.error
    assert outcome.node_evaluations == 1
    assert outcome.output == {"first": "A" * 600_000, "second": "A" * 600_000}


# --- B1 enforcement point: the opset choke-point protocol ---------------------------


class _RecordingGuard:
    """Zero-argument callable guard (opset's existing protocol) extended
    with the per-value check hook the hardened limiter provides."""

    def __init__(self):
        self.calls = []

    def __call__(self):
        self.calls.append("guard")

    def check_value(self, op, what, value):
        self.calls.append(("check_value", op, what, type(value).__name__))


def test_evaluate_guard_checks_operands_then_result_at_the_choke_point():
    guard = _RecordingGuard()
    result = opset._evaluate("string.concat", {"a": "x", "b": "y"}, {}, guard)
    assert result == "xy"
    assert guard.calls == [
        "guard",
        ("check_value", "string.concat", "input port 'a'", "str"),
        ("check_value", "string.concat", "input port 'b'", "str"),
        ("check_value", "string.concat", "result", "str"),
    ]


def test_evaluate_guard_operand_rejection_preempts_application():
    """The operand check fires BEFORE the op function runs: a guard that
    rejects port 'a' must produce the resource error, not the op's own
    division_by_zero."""

    class _RejectingA:
        def __call__(self):
            pass

        def check_value(self, op, what, value):
            if what == "input port 'a'":
                raise OpError("resource_limit", f"{op}: {what} over cap")

    with pytest.raises(OpError) as ei:
        opset._evaluate("number.divide", {"a": 1, "b": 0}, {}, _RejectingA())
    assert ei.value.kind == "resource_limit"


def test_evaluate_guard_result_rejection_fires_after_application():
    class _RejectingResults:
        def __call__(self):
            pass

        def check_value(self, op, what, value):
            if what == "result":
                raise OpError("resource_limit", f"{op}: result over cap")

    with pytest.raises(OpError) as ei:
        opset._evaluate("number.add", {"a": 2, "b": 3}, {}, _RejectingResults())
    assert ei.value.kind == "resource_limit"


def test_evaluate_without_value_guard_is_unchanged():
    """A plain zero-argument callable guard (the pre-hardening protocol)
    still works: only the budget/timeout hook fires, no value checks."""

    calls = []

    def plain_guard():
        calls.append("guard")

    assert opset._evaluate("string.concat", {"a": "x", "b": "y"}, {}, plain_guard) == "xy"
    assert calls == ["guard"]
