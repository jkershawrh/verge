"""Differential testing: candidate graph vs a reference, input by input.

``run_differential`` compares the output of the candidate ``graph`` (through
the injected :class:`~verge.verification.Executor`) against a ``reference``
that is either another graph dict (executed through the same executor) or a
Python callable ``input -> output``. Comparison is type-sensitive JSON deep
equality.

The case pool is the task's declared inputs (verbatim, deduplicated) plus
cases from :func:`verge.verification.generators.generate_cases` seeded from
the task's input schema and declared cases.

Honesty (non-negotiable): agreement on a finite sample is empirical
confidence, NOT an equivalence proof. Every claim_scope produced here states
that sentence with the actual case count. A run with zero cases FAILS —
agreement on nothing establishes nothing.

Like the property runner, this returns a runner *report* (its outcome may
carry a report-only ``reason``); build contract evidence with
``build_evidence(..., outcome=contract_outcome(report["outcome"]), ...)``.

Error attribution: candidate-side execution failures (status error/timeout)
count as ``failed`` (the artifact under test failed); reference-side
failures and executor-contract violations count as ``errors`` (the
comparison could not be established, and the candidate is not blamed for the
reference's failure).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from verge.hashing import canonical_json, digest_json
from verge.verification import execute_guarded, json_equal, preview_json
from verge.verification.generators import generate_cases

if TYPE_CHECKING:
    from verge.verification import Executor

_MAX_FAILURE_EXAMPLES = 10

_GENERATOR_LABEL = "verge.verification.generators@1+task.test_cases"


def run_differential(
    *,
    graph: dict,
    reference: dict | Any,
    task: dict,
    executor: Executor,
    n_cases: int = 50,
    seed: int = 0,
) -> dict:
    """Compare ``graph`` against ``reference`` over declared + generated cases.

    Args:
        graph: candidate computational graph under test.
        reference: a graph dict (executed via ``executor``) or a Python
            callable ``input -> output``. Anything else raises TypeError.
        task: task providing input_schema and declared acceptance cases.
        executor: injected executor used for BOTH graphs (see the Executor
            protocol).
        n_cases: number of cases to generate (declared inputs are added on
            top, verbatim).
        seed: deterministic generator seed.

    Returns:
        runner report (kind "differential"); verdict pass iff ``failed == 0``
        and ``errors == 0`` and at least one case was actually compared.
    """
    graph_ref = digest_json(graph)

    if isinstance(reference, dict):
        reference_kind = "graph"
    elif callable(reference):
        reference_kind = "callable"
    else:
        raise TypeError(
            "reference must be a graph dict or a callable input->output, "
            f"got {type(reference).__name__}"
        )

    parts = _task_parts(task)
    if not parts.ok:
        return _malformed_report(graph_ref, seed, parts.reason)

    pool, n_declared = _case_pool(parts, n_cases=n_cases, seed=seed)

    passed = failed = errors = 0
    examples: list[dict] = []
    global_reason: str | None = None

    for case in pool:
        case_input = case["input"]

        status, output, exec_error, machinery = execute_guarded(
            executor, graph, case_input
        )
        if machinery:
            errors += 1
            _add_example(examples, case_input, f"error: {exec_error}")
            continue
        if status != "ok":
            failed += 1
            _add_example(
                examples,
                case_input,
                f"candidate execution status={status}: {exec_error}",
            )
            continue

        if reference_kind == "callable":
            try:
                reference_output = reference(case_input)
            except Exception as exc:
                errors += 1
                _add_example(
                    examples,
                    case_input,
                    f"error: reference callable raised {type(exc).__name__}: {exc}",
                )
                continue
        else:
            ref_status, reference_output, ref_error, ref_machinery = (
                execute_guarded(executor, reference, case_input)
            )
            if ref_machinery:
                errors += 1
                _add_example(examples, case_input, f"error: {ref_error}")
                continue
            if ref_status != "ok":
                errors += 1  # reference-side failure: candidate not blamed
                _add_example(
                    examples,
                    case_input,
                    f"error: reference execution status={ref_status}: {ref_error}",
                )
                continue

        if json_equal(output, reference_output):
            passed += 1
        else:
            failed += 1
            _add_example(
                examples,
                case_input,
                f"output mismatch: candidate {preview_json(output)} != "
                f"reference {preview_json(reference_output)}",
            )

    total = len(pool)
    if total == 0:
        global_reason = (
            "no cases: neither declared inputs nor generatable cases were "
            "available; differential agreement on 0 cases establishes nothing"
        )

    verdict = (
        "pass" if failed == 0 and errors == 0 and passed > 0 else "fail"
    )

    return {
        "kind": "differential",
        "verdict": verdict,
        "graph_ref": graph_ref,
        "cases": {
            "count": total,
            "seed": seed,
            "generator": _GENERATOR_LABEL,
        },
        "outcome": {
            "passed": passed,
            "failed": failed,
            "errors": errors,
            "failure_examples": examples[:_MAX_FAILURE_EXAMPLES],
            "reason": global_reason,
        },
        "claim_scope": _claim_scope(
            total=total,
            n_declared=n_declared,
            global_reason=global_reason,
        ),
    }


# --------------------------------------------------------------------------
# internals
# --------------------------------------------------------------------------


class _Parts:
    __slots__ = ("ok", "reason", "input_schema", "test_cases")

    def __init__(self, ok: bool, reason: str, input_schema: dict, test_cases: list):
        self.ok = ok
        self.reason = reason
        self.input_schema = input_schema
        self.test_cases = test_cases


def _task_parts(task: Any) -> _Parts:
    if not isinstance(task, dict):
        return _Parts(False, "malformed task: not an object", {}, [])
    input_schema = task.get("input_schema")
    acceptance = task.get("acceptance")
    if not isinstance(input_schema, dict):
        return _Parts(False, "malformed task: input_schema missing or not an object", {}, [])
    if not isinstance(acceptance, dict):
        return _Parts(False, "malformed task: acceptance missing or not an object", {}, [])
    test_cases = acceptance.get("test_cases")
    if not isinstance(test_cases, list):
        return _Parts(
            False, "malformed task: acceptance.test_cases missing or not a list", {}, []
        )
    return _Parts(True, "", input_schema, test_cases)


def _case_pool(parts: _Parts, *, n_cases: int, seed: int) -> tuple[list[dict], int]:
    """Declared inputs verbatim (deduplicated) + generated cases.

    Returns ``(pool, n_declared)``.
    """
    pool: list[dict] = []
    seen: set[str] = set()
    for index, case in enumerate(parts.test_cases):
        value = (
            case["input"] if isinstance(case, dict) and "input" in case else case
        )
        key = canonical_json(value)
        if key not in seen:
            seen.add(key)
            name = (
                case.get("name") if isinstance(case, dict) else None
            ) or f"declared-{index:04d}"
            pool.append({"name": name, "input": value})
    n_declared = len(pool)
    pool.extend(
        generate_cases(
            input_schema=parts.input_schema,
            declared_cases=parts.test_cases,
            n=n_cases,
            seed=seed,
        )
    )
    return pool, n_declared


def _add_example(examples: list[dict], case_input: Any, reason: str) -> None:
    if len(examples) < _MAX_FAILURE_EXAMPLES:
        examples.append({"case": case_input, "reason": reason})


def _claim_scope(*, total: int, n_declared: int, global_reason: str | None) -> str:
    parts = [
        f"Agreement on {total} cases is empirical confidence, not equivalence "
        f"proof. Cases: {n_declared} declared task inputs plus "
        f"{total - n_declared} cases from the seeded generator over "
        f"task.input_schema. Agreement on a finite sample does not rule out "
        f"disagreement on untested inputs; no formal equivalence "
        f"(exhaustive input coverage, semantic proof, or bisimulation) was "
        f"established."
    ]
    if global_reason:
        parts.append(f"Verdict fail: {global_reason}.")
    return " ".join(parts)


def _malformed_report(graph_ref: str, seed: int, reason: str) -> dict:
    return {
        "kind": "differential",
        "verdict": "fail",
        "graph_ref": graph_ref,
        "cases": {"count": 0, "seed": seed, "generator": "none"},
        "outcome": {
            "passed": 0,
            "failed": 0,
            "errors": 1,
            "failure_examples": [],
            "reason": reason,
        },
        "claim_scope": (
            f"Run aborted: {reason}. No verification claims are made; this "
            f"record is negative evidence of runnability only, not of "
            f"graph behavior."
        ),
    }
