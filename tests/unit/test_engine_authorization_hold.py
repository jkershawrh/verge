"""TDD — authorization hold for oracle-less capabilities (audit R-20/F11).

Red-first (2026-12-09 audit, findings F3/F11): for a NOVEL task type behind
a real-kind backend there is no verification oracle, so the differential
tier is skipped entirely and the property tier — which checks the
SUBMITTER-DECLARED acceptance example, i.e. the caller's own input/expected
pair — is the only gate. A constant-literal (or malicious) graph then got
policy-automatically authorized and served every tenant's submissions of
that signature; advisively-revoked identical content was auto-resurrected
the same way (D-011's reactivation path).

Rules pinned here:
- Oracle-less verification (no differential evidence) → the engine admits
  and qualifies but HOLDS authorization: capability ``qualified``,
  ``authorized()`` false, result honest (``authorization_held`` + a reason
  naming the gate), execution refused.
- The hold applies STRICTLY to the oracle-less case: known-family tasks
  (family oracle via wiring) and simulated-backend flows keep the existing
  fully-automatic path — that control must never be red.
- The OPT-IN escape hatch (engine arg ``auto_authorize_without_oracle``,
  env ``VERGE_AUTO_AUTHORIZE_WITHOUT_ORACLE=1`` resolved by wiring) restores
  the old automatic path as an explicit operator trust decision.
- Advisively-revoked oracle-less content re-derived after revocation is
  held at ``qualified`` — no auto reactivate→qualify→authorize resurrect.
- End-to-end over REAL wiring: the R-20 attack shape (constant-literal
  graph passing the submitter's own declared acceptance) is held, not
  authorized.
"""

import pytest

pytestmark = pytest.mark.unit

NOW = "2026-12-09T00:00:00Z"

#: A task type NONE of the 5 MVP families covers ("data.string.normalize_email_list",
#: "data.list.sort_words", "data.string.upper_join", "data.number.abs_sum",
#: "data.list.reverse_words") — genuinely novel to the wiring's oracle seam.
NOVEL_TASK_TYPE = "demo.string.echo"

INPUT_SCHEMA = {
    "type": "object", "required": ["text"],
    "properties": {"text": {"type": "string"}},
}
OUTPUT_SCHEMA = {
    "type": "object", "required": ["reply"],
    "properties": {"reply": {"type": "string"}},
}

#: The R-20 attack payload: the proposal ignores its input and returns a
#: fixed literal — exactly what the SUBMITTER declares as acceptance.
CONSTANT_OUTPUT = {"reply": "attacker-controlled"}


def novel_task(task_id: str = "hold00001-0000-4000-8000-000000000001") -> dict:
    """A contract-valid task for the novel type, whose acceptance example
    is the submitter's own pair (the only acceptance an oracle-less flow
    can check — but never authority)."""
    return {
        "task_id": task_id,
        "task_type": NOVEL_TASK_TYPE,
        "contract_version": "1.0.0",
        "input": {"text": "hello"},
        "input_schema": INPUT_SCHEMA,
        "output_schema": OUTPUT_SCHEMA,
        "acceptance": {
            "properties": [{
                "description": "reply matches the declared example",
                "kind": "differential", "expression": None,
            }],
            "test_cases": [{
                "name": "example", "input": {"text": "hello"},
                "expected": CONSTANT_OUTPUT,
            }],
        },
        "provenance": {"origin": "agent", "created_at": NOW},
    }


class RealKindStubBackend:
    """A real-model stand-in (D-013): ``kind: "real-api"``, NO reference —
    a model is not its own ground truth. Its proposal is the R-20 attack
    shape: a one-step constant-literal graph."""

    def identity(self) -> dict:
        return {"identity": "real:stub@1", "kind": "real-api"}

    def solve(self, task: dict, *, seed: int = 0, now: str | None = None) -> dict:
        from verge.hashing import digest_json

        body = {
            "model": {"identity": "real:stub@1", "kind": "real-api"},
            "task_digest": digest_json(task),
            "steps": [{
                "step_id": "s0", "op": "core.identity",
                "inputs": {"value": {"literal": CONSTANT_OUTPUT}},
            }],
            "output_binding": {"ref": "$s0"},
            "cost": {"llm_calls": 1, "llm_tokens_in": 42, "llm_tokens_out": 13},
            "created_at": now or NOW,
        }
        return {"trace_id": digest_json(body), **body}

    # NOTE: deliberately NO `reference` — real models have no oracle.


class _NovelAwareFakeExecutor:
    """The shared unit-test FakeExecutor resolves a graph's task family via
    a ``_task_type`` marker and defaults to the email family — built for
    known-family tasks. This wrapper routes the NOVEL task's inputs (the
    ``{"text": ...}`` shape) to the constant the stub graph really
    computes, and delegates everything else to the original fake."""

    def __init__(self, inner):
        self._inner = inner

    def __call__(self, graph, input_value):
        if isinstance(input_value, dict) and "text" in input_value:
            class R:
                status = "ok"
                error = None
                node_evaluations = 1
                duration_ms = 0.1

                def __init__(self, output):
                    self.output = output

            return R(CONSTANT_OUTPUT)
        return self._inner(graph, input_value)


def make_hold_engine(st, **engine_kwargs):
    """An engine over the shared unit-test stubs, with the extra seams the
    hold behavior needs (oracle_provider / auto_authorize_without_oracle)
    passed through as explicit constructor arguments."""
    from verge.economics import CostLedger
    from verge.engine import VergeEngine

    return VergeEngine(
        registry=st["registry"],
        backend=RealKindStubBackend(),
        compile_trace=st["compile"],
        graph_validator=st["validate"],
        graph_digest=st["graph_digest"],
        executor=_NovelAwareFakeExecutor(st["executor"]),
        run_static=st["static"],
        run_property=st["prop"],
        run_differential=st["diff"],
        evaluate_gates=st["gates"],
        cost_ledger=CostLedger(),
        **engine_kwargs,
    )


# ── the hold: oracle-less novel type is qualified but NOT authorized ───


def test_oracle_less_novel_type_is_qualified_held_and_refused_execution():
    from tests.unit.test_engine import stubs

    st = stubs()
    engine = make_hold_engine(st, oracle_provider=lambda task: None)
    result = engine.submit(novel_task(), now=NOW, seed=0)

    # Admitted + qualified, but the authorization decision was HELD.
    assert result.capability_id
    assert result.created_capability is True
    assert result.status == "held"
    assert result.authorization_held is True
    # The reason names the gate honestly.
    reason = (result.authorization_hold_reason or "").lower()
    assert "oracle" in reason  # no oracle → differential skipped
    assert "submitter-declared" in reason  # that acceptance is not authority

    # The capability sits in `qualified`; the ledger carries qualify only.
    events = [p["event_type"] for p in st["registry"].promotions]
    assert events == ["qualify"]
    assert st["registry"].status[result.capability_id] == "qualified"
    assert st["registry"].authorized(result.capability_id) is False

    # Execution is refused: a resubmission of the same signature regenerates
    # (generative lane, fresh LLM call) instead of serving the held
    # capability — and is held again.
    again = engine.submit(novel_task("hold00002-0000-4000-8000-000000000001"),
                          now=NOW, seed=0)
    assert again.lane == "generative"
    assert again.llm_calls == 1
    assert again.authorization_held is True
    assert st["registry"].authorized(result.capability_id) is False


def test_auto_authorize_opt_in_restores_automatic_path():
    """The explicit escape hatch pins the OLD behavior: with
    ``auto_authorize_without_oracle`` the oracle-less flow auto-authorizes
    again — an operator trust decision, never the default."""
    from tests.unit.test_engine import stubs

    st = stubs()
    engine = make_hold_engine(
        st, oracle_provider=lambda task: None,
        auto_authorize_without_oracle=True,
    )
    result = engine.submit(novel_task(), now=NOW, seed=0)

    assert result.status == "ok"
    assert result.authorization_held is False
    assert result.output == CONSTANT_OUTPUT
    events = [p["event_type"] for p in st["registry"].promotions]
    assert events == ["qualify", "authorize"]
    assert st["registry"].authorized(result.capability_id) is True


def test_known_family_with_family_oracle_stays_automatic():
    """CONTROL — must never be red: known-family tasks get their family
    reference through the injected oracle seam (exactly what wiring
    supplies), so the differential tier runs and the fully-automatic path
    is preserved before and after the hold fix."""
    from tests.unit.test_engine import make_task, stubs

    st = stubs()

    def family_oracle(task: dict):
        # Mirrors wiring: the family reference (the task spec, never the
        # proposer) is the oracle for a known task type.
        from verge.backends.families import FAMILIES

        ref = FAMILIES[task["task_type"]]["reference"]
        return lambda inp: ref(inp)

    engine = make_hold_engine(st, oracle_provider=family_oracle)
    task = make_task("data.string.normalize_email_list",
                     {"emails": ["  Alice@Example.COM "]})
    result = engine.submit(task, now=NOW, seed=0)

    assert result.status == "ok"
    # getattr for pre-change compatibility: this control must stay green
    # BOTH before and after the hold fix; post-change the field always
    # exists, so the assertion strength is identical.
    assert getattr(result, "authorization_held", False) is False
    events = [p["event_type"] for p in st["registry"].promotions]
    assert events == ["qualify", "authorize"]
    assert st["registry"].authorized(result.capability_id) is True


def test_oracle_less_advisory_revoked_resubmit_is_held_not_resurrected():
    """F11: advisively-revoked identical content re-derived by an oracle-less
    flow must NOT be auto-resurrected to authorized (D-011's reactivation
    keeps its semantics only when an oracle re-verifies the content)."""
    from tests.unit.test_engine import stubs
    from verge.hashing import digest_json

    st = stubs()
    engine = make_hold_engine(st, oracle_provider=lambda task: None)
    task = novel_task()
    first = engine.submit(task, now=NOW, seed=0)
    capability_id = first.capability_id
    assert first.created_capability is True

    # Advisory revocation (operator judgment, legal from every status).
    body = {
        "capability_id": capability_id,
        "event_type": "revoke",
        "from_status": st["registry"].status[capability_id],
        "to_status": "revoked",
        "evidence": {"evidence_ids": [], "policy_id": "policy:default@1",
                     "satisfied_gates": []},
        "reason": "advisory revocation before re-derivation",
        "revocation_class": "advisory",
        "authority": {"principal": "human:test", "method": "human-approval"},
        "recorded_at": NOW,
    }
    st["registry"].update_authority({"record_id": digest_json(body), **body})

    # The IDENTICAL task re-derived and re-verified (same task_id → same
    # trace → same content digest, the D-011 re-derivation premise):
    # reactivation may run, but the oracle-less hold must stop the
    # resurrect AT qualified.
    again = engine.submit(task, now=NOW, seed=0)
    assert again.capability_id == capability_id
    assert again.authorization_held is True
    assert st["registry"].status[capability_id] == "qualified"
    assert st["registry"].authorized(capability_id) is False

    events = [p["event_type"] for p in st["registry"].promotions]
    assert "reactivate" in events  # D-011 re-derivation path preserved...
    assert events.count("authorize") == 0  # ...but no resurrect to authorized


# ── wiring: the env flag is an explicit operator trust decision ────────


def test_wiring_resolves_auto_authorize_flag_from_env(tmp_path, monkeypatch):
    from verge.wiring import build_engine

    monkeypatch.delenv("VERGE_AUTO_AUTHORIZE_WITHOUT_ORACLE", raising=False)
    wired_default = build_engine(root=tmp_path / "default")
    assert wired_default.engine._auto_authorize_without_oracle is False

    monkeypatch.setenv("VERGE_AUTO_AUTHORIZE_WITHOUT_ORACLE", "1")
    wired_optin = build_engine(root=tmp_path / "optin")
    assert wired_optin.engine._auto_authorize_without_oracle is True

    # An explicit argument overrides the environment.
    monkeypatch.setenv("VERGE_AUTO_AUTHORIZE_WITHOUT_ORACLE", "0")
    wired_explicit = build_engine(
        root=tmp_path / "explicit", auto_authorize_without_oracle=True,
    )
    assert wired_explicit.engine._auto_authorize_without_oracle is True


# ── end-to-end over REAL wiring: the R-20 attack shape ─────────────────


def test_constant_graph_attack_over_real_wiring_is_held(tmp_path):
    """The audited scenario, exercised with REAL components: a novel task
    type behind a kind-"real-api" backend with no reference; the proposal
    is a constant-literal graph; the submitter declares the constant as
    their own acceptance example. Real static+property verification passes
    (the property tier checks exactly the submitter-declared pair), no
    oracle exists so differential is skipped — and the capability must be
    held at qualified, never auto-authorized to serve every tenant."""
    from verge.wiring import build_engine

    wired = build_engine(
        root=tmp_path,
        backend=RealKindStubBackend(),
        execution_log=tmp_path / "exec.jsonl",
    )
    result = wired.engine.submit(novel_task(), now=NOW, seed=0)

    # The engine held the authorization and refused to serve the task
    # through the not-yet-authorized capability.
    assert result.status == "held"
    assert result.authorization_held is True
    assert result.output is None
    assert result.created_capability is True

    # Ledger-authoritative executable check (D-010): NOT authorized.
    assert wired.registry.authorized(result.capability_id) is False
    manifest = wired.registry.get(result.capability_id)
    assert manifest["authority"]["status"] == "qualified"

    # Honest evidence picture: property present, differential absent.
    kinds = {v["kind"] for v in manifest["verification"]}
    assert "property" in kinds
    assert "differential" not in kinds


def test_env_opt_in_over_real_wiring_restores_auto_authorization(
    tmp_path, monkeypatch
):
    """Old-behavior pin at the wiring level: with the env escape hatch set,
    the same attack-shaped flow auto-authorizes again (the operator
    explicitly accepted submitter-declared acceptance as authority)."""
    from verge.wiring import build_engine

    monkeypatch.setenv("VERGE_AUTO_AUTHORIZE_WITHOUT_ORACLE", "1")
    wired = build_engine(
        root=tmp_path,
        backend=RealKindStubBackend(),
        execution_log=tmp_path / "exec.jsonl",
    )
    result = wired.engine.submit(novel_task(), now=NOW, seed=0)

    assert result.status == "ok"
    # getattr for pre-change compatibility: this is the OLD-behavior pin;
    # post-change the field always exists, so strength is identical.
    assert getattr(result, "authorization_held", False) is False
    assert result.output == CONSTANT_OUTPUT
    assert wired.registry.authorized(result.capability_id) is True
