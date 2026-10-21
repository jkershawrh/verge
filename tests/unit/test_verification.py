"""TDD — the verification engine: static, property, differential, evidence, gates.

Red-first discipline: these tests were observed failing (collection error —
package absent) before verge.verification existed.

Honesty posture under test (AGENTS.md: never confuse passing tests with formal
correctness):
- claim_scope fields must state what evidence does NOT establish
- uncheckable acceptance properties are listed, never counted as passed
- vacuous acceptance (no expected outputs, no checkable properties) can never
  yield a pass
- differential agreement is labeled empirical confidence, never equivalence
"""

import copy
import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
GOLDEN_TASK = json.loads(
    (REPO / "contracts" / "examples" / "task.valid.json").read_text()
)
GOLDEN_GRAPH = json.loads(
    (REPO / "contracts" / "examples" / "graph.valid.json").read_text()
)

GRAPH_REF_A = "a" * 64
CAPABILITY_ID = "0123456789abcdef" * 4
CREATED_AT = "2026-10-21T00:00:00Z"

LOWERCASE_EXPR = json.dumps(
    {
        "type": "object",
        "required": ["normalized"],
        "properties": {
            "normalized": {
                "type": "array",
                "items": {"type": "string", "pattern": "^[^A-Z]*$"},
            }
        },
    }
)

DEEP_NO_CASES_TASK = {
    "task_id": "deep-no-cases-1",
    "task_type": "data.object.reshape",
    "contract_version": "1.0.0",
    "input": {"user": {"name": "x", "emails": []}},
    "input_schema": {
        "type": "object",
        "required": ["user"],
        "properties": {
            "user": {
                "type": "object",
                "required": ["name"],
                "properties": {"name": {"type": "string"}},
            }
        },
    },
    "output_schema": {"type": "object"},
    "acceptance": {"properties": [], "test_cases": []},
    "provenance": {"origin": "test", "created_at": "2026-10-21T00:00:00Z"},
}


# --------------------------------------------------------------------------
# Stubs for the injected dependencies (GraphValidator / Executor protocols).
# The real verge.ir.validate_graph and verge.runtime.execute_graph are wired
# by the engine layer; they do not exist yet by design.
# --------------------------------------------------------------------------


class StubOutcome:
    """Result object matching the Executor contract (status/output/error)."""

    def __init__(self, status, output=None, error=None):
        self.status = status
        self.output = output
        self.error = error


def good_executor(graph, task_input):
    """Computes trim+lower correctly (what the golden graph specifies)."""
    return StubOutcome(
        "ok", {"normalized": [e.strip().lower() for e in task_input["emails"]]}
    )


def uppercasing_executor(graph, task_input):
    """WRONG implementation: uppercases instead of lowercasing."""
    return StubOutcome(
        "ok", {"normalized": [e.strip().upper() for e in task_input["emails"]]}
    )


def erroring_executor(graph, task_input):
    return StubOutcome("error", None, "synthetic node failure")


def raising_executor(graph, task_input):
    raise RuntimeError("executor exploded")


def clean_validator(graph):
    return []


def dirty_validator(graph):
    return [
        "nodes[1]: unknown op 'list.mapp'",
        "output_binding: dangling ref $n9",
    ]


def raising_validator(graph):
    raise RuntimeError("validator exploded")


def lowercase_reference(task_input):
    return {"normalized": [e.strip().lower() for e in task_input["emails"]]}


# --------------------------------------------------------------------------
# Protocols and shared helpers
# --------------------------------------------------------------------------


def test_stubs_satisfy_the_injected_protocols():
    from verge.verification import Executor, GraphValidator

    assert isinstance(clean_validator, GraphValidator)
    assert isinstance(good_executor, Executor)


def test_normalize_execution_result_attribute_object():
    from verge.verification import normalize_execution_result

    status, output, error = normalize_execution_result(
        StubOutcome("ok", {"x": 1}, None)
    )
    assert (status, output, error) == ("ok", {"x": 1}, None)


def test_normalize_execution_result_dict_form():
    from verge.verification import normalize_execution_result

    status, output, error = normalize_execution_result(
        {"status": "timeout", "output": None, "error": "timed out"}
    )
    assert status == "timeout"
    assert output is None
    assert error == "timed out"


def test_normalize_execution_result_tuple_form():
    from verge.verification import normalize_execution_result

    status, output, error = normalize_execution_result(("ok", 5, None))
    assert (status, output, error) == ("ok", 5, None)


def test_normalize_execution_result_unknown_status_is_error():
    from verge.verification import normalize_execution_result

    status, output, error = normalize_execution_result(StubOutcome("crashed"))
    assert status == "error"
    assert output is None
    assert error and "unknown status" in error


def test_normalize_execution_result_unrecognized_result_is_error():
    from verge.verification import normalize_execution_result

    status, output, error = normalize_execution_result("just a value")
    assert status == "error"
    assert output is None
    assert error and "unrecognized" in error


def test_json_equal_is_deep_and_type_sensitive():
    from verge.verification import json_equal

    assert json_equal({"a": [1, {"b": 2}]}, {"a": [1, {"b": 2}]})
    assert not json_equal({"a": 1}, {"a": 1.0})  # 1 and 1.0 are distinct JSON
    assert not json_equal(True, 1)
    assert not json_equal([1, 2], [1, 2, 3])
    assert not json_equal({"a": 1}, {"b": 1})


# --------------------------------------------------------------------------
# static.py
# --------------------------------------------------------------------------


def test_static_pass_builds_contract_valid_evidence():
    from verge.contracts import validate
    from verge.hashing import digest_json
    from verge.verification.evidence import evidence_digest
    from verge.verification.static import run_static

    record = run_static(GOLDEN_GRAPH, graph_validator=clean_validator)
    assert record["kind"] == "static"
    assert record["verdict"] == "pass"
    assert record["outcome"]["failed"] == 0
    assert record["outcome"]["errors"] == 0
    assert record["graph_ref"] == digest_json(GOLDEN_GRAPH)
    claim_scope = record["claim_scope"].lower()
    assert "structural validity only" in claim_scope
    assert "no behavioral claims" in claim_scope
    validate(record, "verge.verification-evidence")
    assert evidence_digest(record) == record["evidence_id"]


def test_static_fail_records_validator_errors():
    from verge.contracts import validate
    from verge.verification.static import run_static

    record = run_static(GOLDEN_GRAPH, graph_validator=dirty_validator)
    assert record["verdict"] == "fail"
    assert record["outcome"]["failed"] >= 1
    examples = record["outcome"]["failure_examples"]
    assert len(examples) == 2
    assert any("unknown op" in e["reason"] for e in examples)
    validate(record, "verge.verification-evidence")


def test_static_opset_mismatch_fails():
    from verge.verification.static import run_static

    record = run_static(
        GOLDEN_GRAPH, graph_validator=clean_validator, opset_version="9.9.9"
    )
    assert record["verdict"] == "fail"
    assert any(
        "opset" in e["reason"].lower()
        for e in record["outcome"]["failure_examples"]
    )


def test_static_validator_exception_is_recorded_not_raised():
    from verge.contracts import validate
    from verge.verification.static import run_static

    record = run_static(GOLDEN_GRAPH, graph_validator=raising_validator)
    assert record["verdict"] == "fail"
    assert record["outcome"]["errors"] == 1
    assert any(
        "validator exploded" in e["reason"]
        for e in record["outcome"]["failure_examples"]
    )
    validate(record, "verge.verification-evidence")


# --------------------------------------------------------------------------
# properties.py
# --------------------------------------------------------------------------


def test_property_golden_task_passes():
    from verge.hashing import digest_json
    from verge.verification.properties import run_property_tests

    report = run_property_tests(
        graph=GOLDEN_GRAPH, task=GOLDEN_TASK, executor=good_executor
    )
    assert report["kind"] == "property"
    assert report["verdict"] == "pass"
    assert report["graph_ref"] == digest_json(GOLDEN_GRAPH)
    # 1 declared case with expected output + 50 generated cases
    assert report["cases"]["count"] == 51
    assert report["cases"]["seed"] == 0
    outcome = report["outcome"]
    assert outcome["passed"] == 51
    assert outcome["failed"] == 0
    assert outcome["errors"] == 0
    assert outcome["failure_examples"] == []
    assert outcome["properties_total"] == 1
    assert outcome["properties_checkable"] == 0
    assert len(outcome["uncheckable_properties"]) == 1
    assert (
        outcome["uncheckable_properties"][0]["description"]
        == "every output email is lowercase and trimmed"
    )
    claim_scope = report["claim_scope"].lower()
    assert "empirical" in claim_scope
    assert "not a proof" in claim_scope
    assert "every output email is lowercase and trimmed" in report["claim_scope"]


def test_property_wrong_executor_fails_with_failure_examples():
    from verge.verification.properties import run_property_tests

    report = run_property_tests(
        graph=GOLDEN_GRAPH, task=GOLDEN_TASK, executor=uppercasing_executor
    )
    assert report["verdict"] == "fail"
    outcome = report["outcome"]
    assert outcome["failed"] >= 1
    examples = outcome["failure_examples"]
    # Only the declared expected-output case mismatches; generated outputs are
    # schema-valid (uppercase strings are still strings) — deep-compare on the
    # expected case is what catches the wrong implementation.
    assert len(examples) == 1
    assert examples[0]["case"] == {"emails": ["  Alice@Example.COM "]}
    assert "mismatch" in examples[0]["reason"].lower()


def test_property_execution_error_status_fails():
    from verge.verification.properties import run_property_tests

    report = run_property_tests(
        graph=GOLDEN_GRAPH, task=GOLDEN_TASK, executor=erroring_executor
    )
    assert report["verdict"] == "fail"
    assert report["outcome"]["failed"] >= 1
    assert report["outcome"]["failure_examples"]
    assert any(
        "status=error" in e["reason"]
        for e in report["outcome"]["failure_examples"]
    )


def test_property_executor_raising_is_an_error_not_a_crash():
    from verge.verification.properties import run_property_tests

    report = run_property_tests(
        graph=GOLDEN_GRAPH, task=GOLDEN_TASK, executor=raising_executor
    )
    assert report["verdict"] == "fail"
    assert report["outcome"]["errors"] >= 1
    assert any(
        "executor raised" in e["reason"]
        for e in report["outcome"]["failure_examples"]
    )


VACUOUS_TASK = {
    "task_id": "vacuous-1",
    "task_type": "data.string.noop",
    "contract_version": "1.0.0",
    "input": {"emails": ["a@b.co"]},
    "input_schema": GOLDEN_TASK["input_schema"],
    "output_schema": GOLDEN_TASK["output_schema"],
    "acceptance": {
        "properties": [
            {
                "description": "output looks aesthetically pleasing",
                "kind": "invariant",
                "expression": None,
            },
            {
                "description": "output is polite",
                "kind": "invariant",
                "expression": None,
            },
        ],
        "test_cases": [{"name": "only-input", "input": {"emails": ["A@B.CO"]}}],
    },
    "provenance": {"origin": "test", "created_at": "2026-10-21T00:00:00Z"},
}


def test_property_vacuous_task_fails_honestly():
    from verge.verification.properties import run_property_tests

    report = run_property_tests(
        graph=GOLDEN_GRAPH, task=VACUOUS_TASK, executor=good_executor
    )
    assert report["verdict"] == "fail"
    outcome = report["outcome"]
    assert "no machine-checkable acceptance" in (outcome["reason"] or "")
    assert len(outcome["uncheckable_properties"]) == 2
    assert outcome["properties_checkable"] == 0
    # Schema-valid outputs on generated cases are still recorded (retained
    # evidence), but they do NOT turn into an acceptance pass.
    assert outcome["passed"] > 0
    assert outcome["failed"] == 0
    assert "no machine-checkable acceptance" in report["claim_scope"]


def test_property_uncheckable_properties_listed_never_counted():
    from verge.verification.properties import run_property_tests

    task = copy.deepcopy(GOLDEN_TASK)
    task["acceptance"]["properties"] = [
        {"description": "p1", "kind": "invariant", "expression": None},
        {"description": "p2", "kind": "schema", "expression": None},
        {
            "description": "p3",
            "kind": "invariant",
            "expression": "len(output.normalized) == len(input.emails)",
        },
        {"description": "p4", "kind": "metamorphic", "expression": None},
    ]
    report = run_property_tests(
        graph=GOLDEN_GRAPH, task=task, executor=good_executor
    )
    outcome = report["outcome"]
    assert outcome["properties_total"] == 4
    assert outcome["properties_checkable"] == 0
    assert len(outcome["uncheckable_properties"]) == 4
    reasons = {u["description"]: u["reason"] for u in outcome["uncheckable_properties"]}
    assert reasons["p1"] and reasons["p2"] and reasons["p4"]
    assert "expression" in reasons["p3"]  # declared but uninterpreted here
    for description in ("p1", "p2", "p3", "p4"):
        assert description in report["claim_scope"]
    # the expected-output case still carries the verdict
    assert report["verdict"] == "pass"


def _schema_expression_task():
    task = copy.deepcopy(GOLDEN_TASK)
    task["acceptance"]["properties"] = [
        {
            "description": "every output email contains no uppercase characters",
            "kind": "schema",
            "expression": LOWERCASE_EXPR,
        }
    ]
    task["acceptance"]["test_cases"] = [
        {"name": "input-only", "input": {"emails": ["  Alice@Example.COM "]}}
    ]
    return task


def test_property_schema_expression_is_machine_checked():
    from verge.verification.properties import run_property_tests

    report = run_property_tests(
        graph=GOLDEN_GRAPH, task=_schema_expression_task(), executor=good_executor
    )
    assert report["verdict"] == "pass"
    assert report["outcome"]["properties_checkable"] == 1
    assert report["outcome"]["uncheckable_properties"] == []


def test_property_schema_expression_violation_fails():
    from verge.verification.properties import run_property_tests

    report = run_property_tests(
        graph=GOLDEN_GRAPH, task=_schema_expression_task(),
        executor=uppercasing_executor,
    )
    assert report["verdict"] == "fail"
    examples = report["outcome"]["failure_examples"]
    assert examples
    assert any("violates schema property" in e["reason"] for e in examples)


def test_property_non_json_schema_expression_is_uncheckable():
    from verge.verification.properties import run_property_tests

    task = copy.deepcopy(GOLDEN_TASK)
    task["acceptance"]["properties"] = [
        {
            "description": "conforms",
            "kind": "schema",
            "expression": "the output schema, obviously",
        }
    ]
    report = run_property_tests(
        graph=GOLDEN_GRAPH, task=task, executor=good_executor
    )
    assert report["outcome"]["properties_checkable"] == 0
    assert len(report["outcome"]["uncheckable_properties"]) == 1


def test_property_generator_cases_override():
    from verge.verification.properties import run_property_tests

    report = run_property_tests(
        graph=GOLDEN_GRAPH,
        task=GOLDEN_TASK,
        executor=good_executor,
        generator_cases=[{"name": "ext-0", "input": {"emails": ["MiXeD@CaSe.COM"]}}],
    )
    assert report["verdict"] == "pass"
    assert report["cases"]["count"] == 2  # 1 expected + 1 external
    assert report["cases"]["seed"] is None  # externally supplied: no seed claim
    assert report["cases"]["generator"] == "external+task.test_cases"
    assert report["outcome"]["passed"] == 2


def test_property_malformed_task_fails_without_crashing():
    from verge.verification.properties import run_property_tests

    report = run_property_tests(
        graph=GOLDEN_GRAPH, task={"input_schema": {}}, executor=good_executor
    )
    assert report["verdict"] == "fail"
    assert report["outcome"]["errors"] == 1
    assert "malformed task" in (report["outcome"]["reason"] or "")


def test_property_report_builds_contract_valid_evidence():
    from verge.contracts import validate
    from verge.verification.evidence import build_evidence, contract_outcome
    from verge.verification.properties import run_property_tests

    report = run_property_tests(
        graph=GOLDEN_GRAPH, task=GOLDEN_TASK, executor=good_executor
    )
    evidence = build_evidence(
        kind=report["kind"],
        verdict=report["verdict"],
        capability_id=None,
        graph_ref=report["graph_ref"],
        cases=report["cases"],
        outcome=contract_outcome(report["outcome"]),
        verifier_identity="verge.verification:property-runner",
        verifier_kind="unit-test",
        independence_claim=(
            "Same process as implementation; independent only in module "
            "ownership, not process."
        ),
        claim_scope=report["claim_scope"],
        created_at=CREATED_AT,
    )
    validate(evidence, "verge.verification-evidence")
    # report-only richness is carried by claim_scope, not smuggled into outcome
    assert "uncheckable_properties" not in evidence["outcome"]
    assert "every output email is lowercase and trimmed" in evidence["claim_scope"]


# --------------------------------------------------------------------------
# differential.py
# --------------------------------------------------------------------------


def test_differential_agreement_with_callable_reference():
    from verge.verification.differential import run_differential

    report = run_differential(
        graph=GOLDEN_GRAPH,
        reference=lowercase_reference,
        task=GOLDEN_TASK,
        executor=good_executor,
    )
    assert report["kind"] == "differential"
    assert report["verdict"] == "pass"
    assert report["cases"]["count"] == 51  # 1 declared + 50 generated
    outcome = report["outcome"]
    assert outcome["passed"] == 51
    assert outcome["failed"] == 0
    assert outcome["errors"] == 0
    expected_sentence = (
        f"Agreement on {report['cases']['count']} cases is empirical "
        "confidence, not equivalence proof."
    )
    assert expected_sentence in report["claim_scope"]


def test_differential_agreement_with_graph_reference():
    from verge.verification.differential import run_differential

    reference_graph = copy.deepcopy(GOLDEN_GRAPH)
    reference_graph["opset_version"] = "1.0.0-alt"
    report = run_differential(
        graph=GOLDEN_GRAPH,
        reference=reference_graph,
        task=GOLDEN_TASK,
        executor=good_executor,
    )
    assert report["verdict"] == "pass"
    assert report["outcome"]["errors"] == 0
    assert report["outcome"]["failed"] == 0


def test_differential_disagreement_fails():
    from verge.verification.differential import run_differential

    report = run_differential(
        graph=GOLDEN_GRAPH,
        reference=lowercase_reference,
        task=GOLDEN_TASK,
        executor=uppercasing_executor,
    )
    assert report["verdict"] == "fail"
    outcome = report["outcome"]
    assert outcome["failed"] >= 1
    examples = outcome["failure_examples"]
    assert len(examples) == 10  # bounded at max 10 failure examples
    assert "mismatch" in examples[0]["reason"].lower()


def test_differential_single_case_disagreement_fails():
    from verge.verification.differential import run_differential

    def sneaky_executor(graph, task_input):
        emails = [e.strip().lower() for e in task_input["emails"]]
        # wrong only for the one input containing the marker substring
        if any("trigger" in e for e in emails):
            emails = [e.upper() for e in emails]
        return StubOutcome("ok", {"normalized": emails})

    sneaky_task = copy.deepcopy(GOLDEN_TASK)
    sneaky_task["acceptance"]["test_cases"] = [
        {
            "name": "trigger-case",
            "input": {"emails": ["trigger@example.com"]},
        }
    ]
    report = run_differential(
        graph=GOLDEN_GRAPH,
        reference=lowercase_reference,
        task=sneaky_task,
        executor=sneaky_executor,
    )
    assert report["verdict"] == "fail"
    outcome = report["outcome"]
    assert outcome["failed"] >= 1
    assert outcome["errors"] == 0
    examples = outcome["failure_examples"]
    assert examples
    assert any(
        e["case"] == {"emails": ["trigger@example.com"]} for e in examples
    )


def test_differential_reference_error_is_recorded():
    from verge.verification.differential import run_differential

    def broken_reference(task_input):
        raise ValueError("reference blew up")

    report = run_differential(
        graph=GOLDEN_GRAPH,
        reference=broken_reference,
        task=GOLDEN_TASK,
        executor=good_executor,
    )
    assert report["verdict"] == "fail"
    assert report["outcome"]["errors"] >= 1
    assert report["outcome"]["failed"] == 0


def test_differential_zero_cases_fails_honestly():
    from verge.verification.differential import run_differential

    report = run_differential(
        graph=GOLDEN_GRAPH,
        reference=lowercase_reference,
        task=DEEP_NO_CASES_TASK,
        executor=good_executor,
        n_cases=25,
    )
    assert report["verdict"] == "fail"
    assert report["cases"]["count"] == 0
    assert "no cases" in (report["outcome"]["reason"] or "").lower()


def test_differential_rejects_invalid_reference_type():
    from verge.verification.differential import run_differential

    with pytest.raises(TypeError):
        run_differential(
            graph=GOLDEN_GRAPH,
            reference=42,
            task=GOLDEN_TASK,
            executor=good_executor,
        )


def test_differential_malformed_task_fails_without_crashing():
    from verge.verification.differential import run_differential

    report = run_differential(
        graph=GOLDEN_GRAPH,
        reference=lowercase_reference,
        task={"input_schema": {}},
        executor=good_executor,
    )
    assert report["verdict"] == "fail"
    assert report["outcome"]["errors"] == 1


def test_differential_report_builds_contract_valid_evidence():
    from verge.contracts import validate
    from verge.verification.differential import run_differential
    from verge.verification.evidence import build_evidence, contract_outcome

    report = run_differential(
        graph=GOLDEN_GRAPH,
        reference=lowercase_reference,
        task=GOLDEN_TASK,
        executor=good_executor,
    )
    evidence = build_evidence(
        kind=report["kind"],
        verdict=report["verdict"],
        capability_id=CAPABILITY_ID,
        graph_ref=report["graph_ref"],
        cases=report["cases"],
        outcome=contract_outcome(report["outcome"]),
        verifier_identity="verge.verification:differential-runner",
        verifier_kind="independent-agent",
        independence_claim="Reference implemented by a different author.",
        claim_scope=report["claim_scope"],
        created_at=CREATED_AT,
    )
    validate(evidence, "verge.verification-evidence")


# --------------------------------------------------------------------------
# evidence.py
# --------------------------------------------------------------------------


def _build_evidence_record(**overrides):
    from verge.verification.evidence import build_evidence

    params = dict(
        kind="property",
        verdict="pass",
        capability_id=None,
        graph_ref=GRAPH_REF_A,
        cases={"count": 42, "seed": 7, "generator": "verge.verification.generators@1"},
        outcome={"passed": 42, "failed": 0, "errors": 0, "failure_examples": []},
        verifier_identity="verge.verification:test",
        verifier_kind="unit-test",
        independence_claim="test independence claim",
        claim_scope="Empirical agreement on 42 cases; not a proof.",
        artifacts=None,
        created_at=CREATED_AT,
    )
    params.update(overrides)
    return build_evidence(**params)


def test_build_evidence_produces_contract_valid_record():
    from verge.contracts import validate
    from verge.verification.evidence import evidence_digest

    record = _build_evidence_record()
    validate(record, "verge.verification-evidence")
    assert len(record["evidence_id"]) == 64
    int(record["evidence_id"], 16)  # hex digest
    assert record["evidence_id"] == evidence_digest(record)
    assert "artifacts" not in record  # artifacts=None → key omitted


def test_build_evidence_is_deterministic_for_same_content():
    assert (
        _build_evidence_record()["evidence_id"]
        == _build_evidence_record()["evidence_id"]
    )


def test_build_evidence_is_tamper_evident():
    from verge.verification.evidence import evidence_digest

    record = _build_evidence_record()
    tampered = copy.deepcopy(record)
    tampered["claim_scope"] = "now claims formal equivalence (dishonest)"
    assert evidence_digest(tampered) != tampered["evidence_id"]
    assert evidence_digest(record) == record["evidence_id"]


def test_build_evidence_rejects_nonconforming_outcome():
    from verge.contracts import ContractViolation

    with pytest.raises(ContractViolation):
        _build_evidence_record(
            outcome={
                "passed": 1,
                "failed": 0,
                "errors": 0,
                "failure_examples": [],
                "uncheckable_properties": [],
            }
        )


def test_build_evidence_accepts_capability_and_artifacts():
    from verge.contracts import validate

    record = _build_evidence_record(
        capability_id=CAPABILITY_ID,
        artifacts=[{"path": "evidence/x.json", "sha256": "b" * 64}],
    )
    validate(record, "verge.verification-evidence")
    assert record["capability_id"] == CAPABILITY_ID
    assert record["artifacts"][0]["path"] == "evidence/x.json"


def test_contract_outcome_projects_report_fields():
    from verge.verification.evidence import contract_outcome

    rich = {
        "passed": 5,
        "failed": 2,
        "errors": 1,
        "failure_examples": [{"case": None, "reason": "x"}],
        "uncheckable_properties": [
            {"description": "d", "kind": "invariant", "reason": "r"}
        ],
        "properties_total": 3,
        "properties_checkable": 0,
        "reason": "no machine-checkable acceptance",
    }
    projected = contract_outcome(rich)
    assert projected == {
        "passed": 5,
        "failed": 2,
        "errors": 1,
        "failure_examples": [{"case": None, "reason": "x"}],
    }


# --------------------------------------------------------------------------
# gates.py
# --------------------------------------------------------------------------


def _gate_evidence(kind, verdict, count=50, failed=0, passed=None):
    from verge.verification.evidence import build_evidence

    if passed is None:
        passed = max(count - failed, 0)
    return build_evidence(
        kind=kind,
        verdict=verdict,
        capability_id=None,
        graph_ref=GRAPH_REF_A,
        cases={"count": count, "seed": 1},
        outcome={"passed": passed, "failed": failed, "errors": 0, "failure_examples": []},
        verifier_identity="test",
        verifier_kind="unit-test",
        independence_claim="test",
        claim_scope="test scope",
        created_at=CREATED_AT,
    )


def test_gates_full_happy_policy():
    from verge.verification.gates import evaluate_gates

    result = evaluate_gates(
        [
            _gate_evidence("static", "pass"),
            _gate_evidence("property", "pass", count=50),
            _gate_evidence("differential", "pass", count=51),
        ]
    )
    assert result["ok"] is True
    assert result["satisfied"] == ["static", "property", "differential"]
    assert result["unsatisfied"] == []


def test_gates_missing_required_static():
    from verge.verification.gates import evaluate_gates

    result = evaluate_gates([_gate_evidence("property", "pass", count=50)])
    assert result["ok"] is False
    assert result["unsatisfied"][0]["gate"] == "static"
    assert "missing" in result["unsatisfied"][0]["reason"].lower()


def test_gates_property_below_min_cases():
    from verge.verification.gates import evaluate_gates

    result = evaluate_gates(
        [
            _gate_evidence("static", "pass"),
            _gate_evidence("property", "pass", count=10),
        ]
    )
    assert result["ok"] is False
    entry = [u for u in result["unsatisfied"] if u["gate"] == "property"][0]
    assert "10" in entry["reason"]
    assert "30" in entry["reason"]


def test_gates_fail_verdict_evidence_is_unsatisfied():
    from verge.verification.gates import evaluate_gates

    result = evaluate_gates(
        [
            _gate_evidence("static", "fail"),
            _gate_evidence("property", "pass", count=50),
        ]
    )
    assert result["ok"] is False
    assert any(u["gate"] == "static" for u in result["unsatisfied"])


def test_gates_failed_optional_differential_is_negative_evidence():
    from verge.verification.gates import evaluate_gates

    result = evaluate_gates(
        [
            _gate_evidence("static", "pass"),
            _gate_evidence("property", "pass", count=50),
            _gate_evidence("differential", "fail", count=51),
        ]
    )
    assert result["ok"] is False
    assert any(u["gate"] == "differential" for u in result["unsatisfied"])


def test_gates_extra_kinds_are_not_gated():
    from verge.verification.gates import evaluate_gates

    result = evaluate_gates(
        [
            _gate_evidence("static", "pass"),
            _gate_evidence("property", "pass", count=50),
            _gate_evidence("metamorphic", "fail", count=5),
        ]
    )
    assert result["ok"] is True
    assert "metamorphic" in result["not_gated"]
    assert "metamorphic" not in result["satisfied"]


def test_gates_max_failed_catches_inconsistent_evidence():
    from verge.verification.gates import evaluate_gates

    # Contract-valid but internally inconsistent: verdict "pass" with failed=2.
    # The max_failed policy gate must catch what the verdict field hides.
    result = evaluate_gates(
        [
            _gate_evidence("static", "pass"),
            _gate_evidence("property", "pass", count=50, failed=2),
        ]
    )
    assert result["ok"] is False
    assert any(
        "max_failed" in u["reason"] for u in result["unsatisfied"]
    )


def test_gates_default_policy_is_used_and_not_mutated():
    from verge.verification.gates import DEFAULT_POLICY, evaluate_gates

    snapshot = copy.deepcopy(DEFAULT_POLICY)
    result = evaluate_gates([])
    assert result["ok"] is False  # static + property required, both missing
    assert DEFAULT_POLICY == snapshot


def test_gates_custom_policy_can_relax_static():
    from verge.verification.gates import evaluate_gates

    result = evaluate_gates(
        [_gate_evidence("property", "pass", count=50)],
        policy={
            "static": {"required": False},
            "property": {"required": True, "min_cases": 30},
            "differential": {"required": False},
            "max_failed": 0,
        },
    )
    assert result["ok"] is True
    assert result["satisfied"] == ["property"]


def test_gates_multiple_property_evidences_best_count_counts():
    from verge.verification.gates import evaluate_gates

    result = evaluate_gates(
        [
            _gate_evidence("static", "pass"),
            _gate_evidence("property", "pass", count=10),
            _gate_evidence("property", "pass", count=45),
        ]
    )
    assert result["ok"] is True
    assert "property" in result["satisfied"]


def test_package_reexports_runner_api():
    from verge.verification import (
        DEFAULT_POLICY,
        build_evidence,
        evaluate_gates,
        generate_cases,
        run_differential,
        run_property_tests,
        run_static,
    )

    assert callable(run_static)
    assert callable(generate_cases)
    assert callable(run_property_tests)
    assert callable(run_differential)
    assert callable(build_evidence)
    assert callable(evaluate_gates)
    assert isinstance(DEFAULT_POLICY, dict)
