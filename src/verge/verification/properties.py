"""Property testing orchestration with honest checkability accounting.

``run_property_tests`` executes, in order:
(a) every task acceptance test case that declares an ``expected`` output —
    execute and deep-compare (type-sensitive JSON equality);
(b) generated cases (injected via ``generator_cases`` or produced by
    :func:`verge.verification.generators.generate_cases`) — execute and
    validate outputs against the task ``output_schema``;
(c) accounting of machine-checkable vs uncheckable acceptance properties.

Checkability rules (deliberately conservative — nothing is ever counted as
checked unless it was actually checked):
- kind "invariant"/"schema" with expression null → NOT machine-checked;
  listed in ``outcome.uncheckable_properties``, never counted as passed
- kind "schema" with a non-null expression is machine-checked ONLY when the
  expression is a JSON-encoded JSON Schema: outputs are validated against it.
  Any other expression form is listed as uncheckable-by-this-engine
- kind "invariant" (or unknown) with a non-null expression → uncheckable:
  this engine implements no expression interpreter and will not pretend
- kind "metamorphic"/"differential" → uncheckable here by design (they need
  their own runners)

A task with no expected outputs and no checkable properties is **vacuous**:
verdict FAIL with reason "no machine-checkable acceptance" — never a vacuous
pass, even when generated outputs happen to conform to the output schema
(schema conformance is necessary, not sufficient, for acceptance).

The returned dict is a runner *report*, not yet a contract evidence record:
its ``outcome`` carries report-only fields (``uncheckable_properties``,
``properties_total``, ``properties_checkable``, ``reason``) that the evidence
contract forbids. Build evidence with::

    build_evidence(..., outcome=contract_outcome(report["outcome"]),
                   claim_scope=report["claim_scope"], ...)

— the claim_scope already lists the uncheckable properties, so no honesty
information is lost.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, NamedTuple

from jsonschema import Draft202012Validator

from verge.hashing import digest_json
from verge.verification import json_equal, normalize_execution_result, preview_json
from verge.verification.generators import generate_cases

if TYPE_CHECKING:
    from verge.verification import Executor

_MAX_FAILURE_EXAMPLES = 10

_GENERATOR_LABEL = "verge.verification.generators@1+task.test_cases"
_EXTERNAL_LABEL = "external+task.test_cases"


class _TaskParts(NamedTuple):
    ok: bool
    reason: str
    input_schema: dict
    output_schema: dict
    properties: list
    test_cases: list


def run_property_tests(
    *,
    graph: dict,
    task: dict,
    executor: Executor,
    n_generated: int = 50,
    seed: int = 0,
    generator_cases: list[dict] | None = None,
) -> dict:
    """Run acceptance test cases and generated cases against ``graph``.

    Verdict is pass iff ``failed == 0`` and ``errors == 0`` and ``passed > 0``
    AND the task offers machine-checkable acceptance (at least one expected
    output or one checkable property). "failed" counts failures of the graph
    under test (wrong output, execution error/timeout, schema violation);
    "errors" counts verification-machinery failures (raising executor,
    malformed task).
    """
    graph_ref = digest_json(graph)
    parts = _task_parts(task)
    if not parts.ok:
        return _malformed_report(graph_ref, seed, parts.reason)

    checkable, uncheckable = _classify_properties(parts.properties)
    expected_cases = [
        case
        for case in parts.test_cases
        if isinstance(case, dict) and "expected" in case
    ]

    if generator_cases is not None:
        generated = list(generator_cases)
        cases_seed: int | None = None
        generator_label = _EXTERNAL_LABEL
    else:
        generated = generate_cases(
            input_schema=parts.input_schema,
            declared_cases=parts.test_cases,
            n=n_generated,
            seed=seed,
        )
        cases_seed = seed
        generator_label = _GENERATOR_LABEL

    passed = failed = errors = 0
    examples: list[dict] = []

    def fail(case_input: Any, reason: str) -> None:
        nonlocal failed
        failed += 1
        _add_example(examples, case_input, reason)

    def error(case_input: Any, reason: str) -> None:
        nonlocal errors
        errors += 1
        _add_example(examples, case_input, f"error: {reason}")

    def execute(case_input: Any) -> tuple[str, Any]:
        try:
            raw = executor(graph, case_input)
        except Exception as exc:  # Executor contract: never raise. Violations
            # are machinery errors, not failures of the graph under test.
            error(case_input, f"executor raised {type(exc).__name__}: {exc}")
            return "error", None
        status, output, exec_error = normalize_execution_result(raw)
        if status == "error" and exec_error and (
            "executor raised" in exec_error or "unrecognized" in exec_error
            or "unknown status" in exec_error
        ):
            error(case_input, exec_error)
        return status, output

    # ---- phase (a): declared cases with expected outputs — deep compare ----
    for case in expected_cases:
        case_input = case["input"]
        status, output = execute(case_input)
        if status != "ok":
            if status == "error" and _last_was_machinery_error(examples, errors, failed):
                continue
            fail(
                case_input,
                f"execution status={status}: {_error_from(status, output, examples, case_input)}",
            )
            continue
        if not json_equal(output, case["expected"]):
            name = case.get("name") or "<unnamed>"
            fail(
                case_input,
                f"[{name}] output mismatch: expected "
                f"{preview_json(case['expected'])}, got {preview_json(output)}",
            )
            continue
        violation = _check_schema_expressions(checkable, output)
        if violation is not None:
            fail(case_input, violation)
            continue
        passed += 1

    # ---- phase (b): generated cases — validate against output_schema ----
    output_validator = Draft202012Validator(parts.output_schema)
    for case in generated:
        case_input = (
            case["input"] if isinstance(case, dict) and "input" in case else case
        )
        status, output = execute(case_input)
        if status != "ok":
            if status == "error" and _last_was_machinery_error(examples, errors, failed):
                continue
            fail(
                case_input,
                f"execution status={status}: {_error_from(status, output, examples, case_input)}",
            )
            continue
        if not output_validator.is_valid(output):
            first = next(iter(output_validator.iter_errors(output)), None)
            detail = first.message if first is not None else "schema violation"
            fail(case_input, f"output violates task output_schema: {detail}")
            continue
        violation = _check_schema_expressions(checkable, output)
        if violation is not None:
            fail(case_input, violation)
            continue
        passed += 1

    executed = len(expected_cases) + len(generated)

    # ---- phase (c): checkability accounting and the vacuous-acceptance rule ----
    machine_checkable = bool(expected_cases) or bool(checkable)
    global_reason: str | None = None
    if not machine_checkable:
        global_reason = (
            "no machine-checkable acceptance: the task declares no test cases "
            "with expected outputs and no properties this engine can "
            "machine-check (see uncheckable_properties)"
        )

    verdict = (
        "pass"
        if failed == 0 and errors == 0 and passed > 0 and machine_checkable
        else "fail"
    )

    return {
        "kind": "property",
        "verdict": verdict,
        "graph_ref": graph_ref,
        "cases": {
            "count": executed,
            "seed": cases_seed,
            "generator": generator_label,
        },
        "outcome": {
            "passed": passed,
            "failed": failed,
            "errors": errors,
            "failure_examples": examples[:_MAX_FAILURE_EXAMPLES],
            "uncheckable_properties": uncheckable,
            "properties_total": len(parts.properties),
            "properties_checkable": len(checkable),
            "reason": global_reason,
        },
        "claim_scope": _claim_scope(
            executed=executed,
            n_expected=len(expected_cases),
            n_generated=len(generated),
            checkable=checkable,
            uncheckable=uncheckable,
            global_reason=global_reason,
        ),
    }


# --------------------------------------------------------------------------
# internals
# --------------------------------------------------------------------------


def _last_was_machinery_error(examples, errors, failed) -> bool:
    """True when the most recent recorded example was an error: machinery."""
    if not examples or errors == 0:
        return False
    return examples[-1]["reason"].startswith("error:")


def _error_from(status, output, examples, case_input) -> str:
    for example in reversed(examples):
        if example["case"] is case_input or example["case"] == case_input:
            if example["reason"].startswith("error: "):
                return example["reason"][len("error: "):]
            return example["reason"]
    return status


def _task_parts(task: Any) -> _TaskParts:
    bad = lambda reason: _TaskParts(False, reason, {}, {}, [], [])  # noqa: E731
    if not isinstance(task, dict):
        return bad("malformed task: not an object")
    input_schema = task.get("input_schema")
    output_schema = task.get("output_schema")
    acceptance = task.get("acceptance")
    if not isinstance(input_schema, dict):
        return bad("malformed task: input_schema missing or not an object")
    if not isinstance(output_schema, dict):
        return bad("malformed task: output_schema missing or not an object")
    if not isinstance(acceptance, dict):
        return bad("malformed task: acceptance missing or not an object")
    properties = acceptance.get("properties")
    test_cases = acceptance.get("test_cases")
    if not isinstance(properties, list):
        return bad("malformed task: acceptance.properties missing or not a list")
    if not isinstance(test_cases, list):
        return bad("malformed task: acceptance.test_cases missing or not a list")
    return _TaskParts(True, "", input_schema, output_schema, properties, test_cases)


def _classify_properties(properties: list) -> tuple[list[dict], list[dict]]:
    """Split acceptance properties into (checkable, uncheckable).

    checkable entries: ``{"description", "validator"}`` where validator is a
    Draft202012Validator built from a JSON-encoded schema expression.
    uncheckable entries: ``{"description", "kind", "reason"}`` — always with a
    non-empty honest reason; never counted as passed anywhere.
    """
    checkable: list[dict] = []
    uncheckable: list[dict] = []
    for prop in properties:
        if not isinstance(prop, dict):
            uncheckable.append(
                {
                    "description": str(prop),
                    "kind": None,
                    "reason": "malformed property entry",
                }
            )
            continue
        description = prop.get("description") or "<undescribed property>"
        kind = prop.get("kind")
        expression = prop.get("expression")

        if kind == "metamorphic":
            reason = "metamorphic verification is not performed by the property runner"
        elif kind == "differential":
            reason = "differential verification requires a reference; use run_differential"
        elif expression is None:
            reason = (
                "human-language only (expression is null); this engine has no "
                "natural-language checker"
            )
        elif kind == "schema":
            schema = _parse_schema_expression(expression)
            if schema is None:
                reason = "expression is not a JSON-encoded JSON Schema; NOT checked"
            else:
                checkable.append(
                    {
                        "description": description,
                        "validator": Draft202012Validator(schema),
                    }
                )
                continue
        else:  # invariant or unknown kind with a non-null expression
            reason = (
                "expression present but this engine implements no expression "
                "interpreter; NOT checked"
            )
        uncheckable.append(
            {"description": description, "kind": kind, "reason": reason}
        )
    return checkable, uncheckable


def _parse_schema_expression(expression: Any) -> dict | None:
    """A schema expression is machine-checkable here iff it is a JSON-encoded
    JSON Schema (a documented convention of this engine; anything else is
    honestly reported as uncheckable)."""
    if not isinstance(expression, str):
        return None
    try:
        parsed = json.loads(expression)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    try:
        Draft202012Validator.check_schema(parsed)
    except Exception:
        return None
    return parsed


def _check_schema_expressions(checkable: list[dict], output: Any) -> str | None:
    for entry in checkable:
        validator: Draft202012Validator = entry["validator"]
        if not validator.is_valid(output):
            first = next(iter(validator.iter_errors(output)), None)
            detail = first.message if first is not None else "schema violation"
            return (
                f"output violates schema property {entry['description']!r}: {detail}"
            )
    return None


def _add_example(examples: list[dict], case_input: Any, reason: str) -> None:
    if len(examples) < _MAX_FAILURE_EXAMPLES:
        examples.append({"case": case_input, "reason": reason})


def _claim_scope(
    *,
    executed: int,
    n_expected: int,
    n_generated: int,
    checkable: list[dict],
    uncheckable: list[dict],
    global_reason: str | None,
) -> str:
    parts = [
        f"Empirical agreement on {executed} executed cases ({n_expected} "
        f"declared expected-output cases deep-compared, {n_generated} "
        f"generated cases validated against the task output_schema) within "
        f"the tested input distribution; this is empirical confidence from "
        f"finite testing, not a proof of correctness, and establishes "
        f"nothing about inputs outside the generator distribution."
    ]
    if checkable:
        parts.append(
            f"Machine-checked properties ({len(checkable)}): outputs were "
            f"validated against the JSON Schema encoded in each property "
            f"expression; the natural-language description text was not "
            f"interpreted."
        )
    if uncheckable:
        listing = "; ".join(entry["description"] for entry in uncheckable)
        parts.append(
            f"Uncheckable properties (NOT machine-checked, never counted as "
            f"passed): {listing}."
        )
    if global_reason:
        parts.append(f"Verdict fail: {global_reason}.")
    return " ".join(parts)


def _malformed_report(graph_ref: str, seed: int, reason: str) -> dict:
    return {
        "kind": "property",
        "verdict": "fail",
        "graph_ref": graph_ref,
        "cases": {"count": 0, "seed": seed, "generator": "none"},
        "outcome": {
            "passed": 0,
            "failed": 0,
            "errors": 1,
            "failure_examples": [],
            "uncheckable_properties": [],
            "properties_total": 0,
            "properties_checkable": 0,
            "reason": reason,
        },
        "claim_scope": (
            f"Run aborted: {reason}. No verification claims are made; this "
            f"record is negative evidence of runnability only, not of "
            f"graph behavior."
        ),
    }
