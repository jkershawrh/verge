"""BDD steps for the VERGE capability-journey features.

Given/When/Then over the REAL wired engine (wiring.build_engine): cascade
classification, registry lookup, sandboxed execution, verification gates,
promotion, revocation, cross-backend transfer.
"""

import json
from pathlib import Path

from behave import given, then, when

NOW_FIXTURE = "2026-10-21T00:00:00Z"


def _build_task(family: str, task_input: dict) -> dict:
    from verge.backends.families import FAMILIES

    fam = FAMILIES[family]
    return {
        "task_id": "bdd00000-0000-4000-8000-000000000001",
        "task_type": family,
        "contract_version": "1.0.0",
        "input": task_input,
        "input_schema": fam["input_schema"],
        "output_schema": fam["output_schema"],
        "acceptance": {
            "properties": [
                {
                    "description": "output matches the family reference semantics",
                    "kind": "differential",
                    "expression": None,
                }
            ],
            "test_cases": [
                {
                    "name": "example",
                    "input": fam["example_input"],
                    "expected": fam["reference"](fam["example_input"]),
                }
            ],
        },
        "provenance": {"origin": "test", "created_at": NOW_FIXTURE},
    }


def _submit(context, task=None):
    task = task or context.task
    context.result = context.engine.submit(task, now=context.now, seed=0)
    context.llm_total += context.result.llm_calls
    return context.result


def _reference_output(context):
    from verge.backends.families import FAMILIES

    return FAMILIES[context.family]["reference"](context.task_input)


# ------------------------------------------------- capability_lifecycle


@given("an empty capability registry")
def step_empty_registry(context):
    assert list((context.root / "capabilities").glob("*.json")) == []


@given('a task of family "{family}" with input {key} {payload}')
def step_task_with_input(context, family, key, payload):
    context.family = family
    context.task_input = {key: json.loads(payload)}
    context.task = _build_task(family, context.task_input)


@given("a task violating the verge.task contract")
def step_task_invalid(context):
    context.task = {"task_id": "not-a-task", "missing": "everything"}


@when("the task is submitted to the engine")
def step_submit(context):
    _submit(context)


@when("an identical task is submitted again")
def step_submit_again(context):
    _submit(context)


@when("a task of that family is submitted")
@when("a task of that family is submitted to the engine")
def step_submit_family_task(context):
    from verge.backends.families import FAMILIES

    family = context.family
    context.task_input = FAMILIES[family]["example_input"]
    context.task = _build_task(family, context.task_input)
    _submit(context)


@then('the submission status is "{status}"')
def step_status(context, status):
    assert context.result.status == status, (
        f"expected {status}, got {context.result.status}: {context.result.error}"
    )


@then("the output matches the family reference")
def step_output_matches(context):
    assert context.result.output == _reference_output(context), (
        f"output {context.result.output!r} != reference {_reference_output(context)!r}"
    )


@then("exactly {n:d} LLM call was charged")
def step_llm_calls(context, n):
    assert context.llm_total == n, f"expected {n} LLM calls, got {context.llm_total}"


@then("no additional LLM call was charged")
def step_no_additional_llm(context):
    assert context.llm_total == 1, f"LLM total changed: {context.llm_total}"


@then("no LLM call was charged")
def step_no_llm(context):
    assert context.llm_total == 0, f"LLM calls charged: {context.llm_total}"


@then("the registry holds 1 authorized capability for the family signature")
def step_one_authorized(context):
    matches = context.registry.find_by_signature(
        context.task["task_type"],
        context.task["input_schema"],
        context.task["output_schema"],
    )
    from verge.engine.projection import ledger_authoritative_status

    authorized = [
        m for m in matches
        if ledger_authoritative_status(context.registry, m["capability_id"])
        == "authorized"
    ]
    assert len(authorized) == 1, f"authorized capabilities: {len(authorized)}"


@then("the submission is rejected with a contract violation")
def step_rejected_contract(context):
    assert context.result.status == "rejected"
    assert "verge.task" in (context.result.error or "")


@then('the cost ledger records at least the components "{components}"')
def step_cost_components(context, components):
    recorded = {e["component"] for e in context.engine.cost_ledger.snapshot()}
    expected = {c.strip().strip('"') for c in components.split(",")}
    assert expected <= recorded, f"missing components: {expected - recorded}"


@then("a cost per verified task figure is available")
def step_cpvt(context):
    cpvt = context.engine.cost_ledger.cost_per_verified_task()
    assert cpvt["verified_tasks"] >= 1
    assert cpvt["cost_ms_per_verified_task"] > 0


# ------------------------------------------------- failed_verification


class _SabotagedBackend:
    """Wraps a real backend and corrupts one family's proposal (the
    simulated equivalent of a model proposing a wrong solution)."""

    def __init__(self, inner, family: str, replace_op: str, with_op: str):
        self._inner = inner
        self._family = family
        self._replace = replace_op
        self._with = with_op

    def identity(self):
        return self._inner.identity()

    def reference(self, task_type, input_value):
        return self._inner.reference(task_type, input_value)

    def solve(self, task, *, seed=0, now=None):
        trace = self._inner.solve(task, seed=seed, now=now)
        if task["task_type"] == self._family:
            for step in trace["steps"]:
                if step.get("config", {}).get("op") == self._replace:
                    step["config"]["op"] = self._with
        return trace


@given('a backend that proposes an incorrect solution for family "{family}"')
def step_sabotaged_backend(context, family):
    from verge.backends import make_alpha
    from verge.wiring import build_engine

    context.family = family
    backend = _SabotagedBackend(make_alpha(), family, "number.abs", "core.identity")
    wired = build_engine(
        root=context.root, backend=backend,
        execution_log=context.root / "executions.jsonl",
    )
    context.engine = wired.engine
    context.registry = wired.registry


@then("verification failed with recorded negative evidence")
def step_negative_evidence(context):
    assert context.result.status == "error"
    assert context.result.evidence_ids, "no evidence ids on failed verification"
    stored = list((context.root / "evidence").glob("*.json"))
    assert stored, "no negative evidence retained on disk"


@then("the registry holds no capability for the family signature")
def step_no_capability(context):
    matches = context.registry.find_by_signature(
        context.task["task_type"],
        context.task["input_schema"],
        context.task["output_schema"],
    )
    assert matches == [], f"unexpected capabilities: {matches}"


@then("the engine made no unauthorized authorization")
def step_no_unauthorized(context):
    from verge.engine.projection import ledger_authoritative_status

    for path in (context.root / "capabilities").glob("*.json"):
        manifest = json.loads(path.read_text())
        assert ledger_authoritative_status(
            context.registry, manifest["capability_id"]
        ) != "authorized"


def _admit_unverified_candidate(context, family):
    """Hand-admit a candidate with no passing evidence (empty list)."""
    from verge.backends.families import FAMILIES
    from verge.hashing import digest_json

    fam = FAMILIES[family]
    graph = json.loads(
        (Path(__file__).resolve().parents[4]
         / "contracts" / "examples" / "graph.valid.json").read_text()
    )
    body = {
        "version": 1,
        "name": f"compiled:{family}",
        "task_signature": {
            "task_type": family,
            "input_schema_digest": digest_json(fam["input_schema"]),
            "output_schema_digest": digest_json(fam["output_schema"]),
        },
        "input_schema": fam["input_schema"],
        "output_schema": fam["output_schema"],
        "semantics": {"description": "bdd unverified candidate",
                      "preconditions": [], "postconditions": []},
        "dependencies": [],
        "permissions": {"side_effects": "none", "network": False,
                        "filesystem": False},
        "implementation": {
            "kind": "graph", "graph_ref": digest_json(graph),
            "opset_version": "1.0.0",
            "implementation_digest": digest_json(graph),
        },
        "verification": [],
        "performance_profile": None,
        "authority": {"status": "candidate", "promotion_events": []},
        "provenance": {"created_by": "bdd", "created_at": NOW_FIXTURE,
                       "trace_ref": None, "experiment_id": None},
    }
    manifest = {"capability_id": digest_json(body), **body}
    context.capability_id = context.registry.admit(manifest, graph, [])
    return context.capability_id


@given('a registry holding an unverified candidate capability for "{family}"')
def step_unverified_candidate(context, family):
    _admit_unverified_candidate(context, family)


@when("an authorization is attempted for that capability")
def step_attempt_authorization(context):
    from verge.hashing import digest_json

    body = {
        "capability_id": context.capability_id,
        "event_type": "qualify",
        "from_status": "candidate",
        "to_status": "qualified",
        "evidence": {"evidence_ids": [], "policy_id": "policy:default@1",
                     "satisfied_gates": []},
        "reason": "bdd authorization attempt",
        "authority": {"principal": "policy:default@1",
                      "method": "policy-automatic"},
        "recorded_at": NOW_FIXTURE,
    }
    record = {"record_id": digest_json(body), **body}
    context.registry.update_authority(record)
    context.auth_error = None
    try:
        body["event_type"] = "authorize"
        body["from_status"] = "qualified"
        body["to_status"] = "authorized"
        record = {"record_id": digest_json(body), **body}
        context.registry.update_authority(record)
    except ValueError as exc:
        context.auth_error = str(exc)


@then("the authorization is refused")
def step_authorization_refused(context):
    assert context.auth_error is not None, "authorization was not refused"


@then("the refusal names the missing evidence")
def step_refusal_names_evidence(context):
    assert "evidence" in context.auth_error.lower(), context.auth_error


# ------------------------------------------------- revocation


def _authorized_capability_for(context, family):
    from verge.backends.families import FAMILIES

    context.family = family
    fam = FAMILIES[family]
    context.task_input = fam["example_input"]
    context.task = _build_task(family, context.task_input)
    result = _submit(context)
    assert result.status == "ok"
    context.capability_id = result.capability_id
    return context.capability_id


@given('a registry with an authorized capability for "{family}"')
def step_authorized_capability(context, family):
    _authorized_capability_for(context, family)


@when('the capability is revoked with reason "{reason}"')
def step_revoke(context, reason):
    from verge.hashing import digest_json

    body = {
        "capability_id": context.capability_id,
        "event_type": "revoke",
        "from_status": "authorized",
        "to_status": "revoked",
        "evidence": {"evidence_ids": [], "policy_id": "policy:default@1",
                     "satisfied_gates": []},
        "reason": reason,
        "authority": {"principal": "human:bdd", "method": "human-approval"},
        "recorded_at": NOW_FIXTURE,
    }
    context.registry.update_authority({"record_id": digest_json(body), **body})


@then("the engine does not execute the revoked capability")
def step_not_executed(context):
    assert context.result.lane == "generative", (
        f"revoked capability was used (lane={context.result.lane})"
    )


@then("the task is resolved through the generative lane")
def step_generative_lane(context):
    assert context.result.lane == "generative"
    assert context.result.status == "ok"


@then("the revocation is recorded in the promotion ledger")
def step_ledger_revocation(context):
    events = [
        r["event_type"] for r in context.registry.ledger.iter_records()
        if r["capability_id"] == context.capability_id
    ]
    assert "revoke" in events, f"ledger events: {events}"


@then("a later authorization attempt on the revoked capability is refused")
def step_reauth_refused(context):
    from verge.hashing import digest_json

    body = {
        "capability_id": context.capability_id,
        "event_type": "authorize",
        "from_status": "revoked",
        "to_status": "authorized",
        "evidence": {"evidence_ids": [], "policy_id": "policy:default@1",
                     "satisfied_gates": []},
        "reason": "bdd re-auth attempt",
        "authority": {"principal": "policy:default@1",
                      "method": "policy-automatic"},
        "recorded_at": NOW_FIXTURE,
    }
    try:
        context.registry.update_authority({"record_id": digest_json(body), **body})
        raise AssertionError("re-authorization of revoked capability succeeded")
    except ValueError:
        pass


@when("the capability manifest file is tampered with")
def step_tamper_manifest(context):
    path = context.root / "capabilities" / f"{context.capability_id}.json"
    manifest = json.loads(path.read_text())
    manifest["authority"]["status"] = "authorized"  # resurrect attempt
    path.write_text(json.dumps(manifest))


@then("the tampered projection is detected against the ledger")
def step_tamper_detected(context):
    from verge.engine.projection import projection_is_sound

    assert projection_is_sound(context.registry, context.capability_id) is False


@then("the capability is not served as authorized by the ledger-authoritative check")
def step_not_served_authorized(context):
    from verge.engine.projection import ledger_authoritative_status

    assert ledger_authoritative_status(
        context.registry, context.capability_id
    ) == "revoked"


# ------------------------------------------------- cross_backend_transfer


@given('an engine where backend alpha has an authorized capability for "{family}"')
def step_alpha_authorized(context, family):
    _authorized_capability_for(context, family)


@when("backend beta handles a task of that family")
def step_beta_handles(context):
    from verge.backends import make_beta
    from verge.wiring import build_engine

    wired = build_engine(
        root=context.root, backend=make_beta(),
        execution_log=context.root / "executions.jsonl",
    )
    context.engine = wired.engine
    context.registry = wired.registry
    context.llm_total = 0
    _submit(context)


@then("beta retrieves the capability from the registry")
def step_beta_retrieves(context):
    assert context.result.lane == "registry"
    assert context.result.capability_id == context.capability_id


@then("executes it without regenerating an implementation")
def step_no_regen(context):
    assert context.result.llm_calls == 0
    assert context.result.created_capability is False


@then("zero LLM calls are charged to beta for the execution")
def step_zero_llm_beta(context):
    assert context.llm_total == 0
