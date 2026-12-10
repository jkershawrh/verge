"""TDD — the vertical-slice engine (orchestration logic only).

Red-first: written before verge.engine existed. Unit tests use STUB
components (fake registry/executor/verifier) to pin the ORCHESTRATION
contract; real components are wired in the CBT/integration suite.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
NOW = "2026-10-21T00:00:00Z"


def make_task(task_type, input_value):
    from verge.backends.families import FAMILIES

    fam = FAMILIES[task_type]
    return {
        "task_id": "aaaa1111-2222-3333-4444-555555555555",
        "task_type": task_type,
        "contract_version": "1.0.0",
        "input": input_value,
        "input_schema": fam["input_schema"],
        "output_schema": fam["output_schema"],
        "acceptance": {
            "properties": [
                {"description": "matches family reference", "kind": "differential",
                 "expression": None}
            ],
            "test_cases": [
                {"name": "example", "input": fam["example_input"],
                 "expected": fam["reference"](fam["example_input"])}
            ],
        },
        "provenance": {"origin": "test", "created_at": NOW},
    }


def stubs():
    """Minimal fakes matching the frozen component APIs."""
    from verge.backends.families import FAMILIES

    class FakeRegistry:
        def __init__(self):
            self.manifests = {}
            self.status = {}
            self.evidence = []
            self.promotions = []
            self.graphs = {}

        def admit(self, manifest, graph, evidence):
            cid = manifest["capability_id"]
            if cid in self.manifests:
                return cid  # idempotent, mirroring the real registry
            self.manifests[cid] = manifest
            self.status[cid] = "candidate"
            self.graphs[manifest["implementation"]["graph_ref"]] = graph
            return cid

        def get(self, cid):
            return self.manifests.get(cid)

        def get_graph(self, graph_digest):
            return self.graphs.get(graph_digest)

        def find_by_signature(self, task_type, input_schema, output_schema):
            from verge.hashing import digest_json

            return [
                m for m in self.manifests.values()
                if m["task_signature"]["task_type"] == task_type
                and m["task_signature"]["input_schema_digest"]
                == digest_json(input_schema)
                and m["task_signature"]["output_schema_digest"]
                == digest_json(output_schema)
            ]

        def update_authority(self, record):
            self.promotions.append(record)
            self.status[record["capability_id"]] = record["to_status"]
            manifest = self.manifests.get(record["capability_id"])
            if manifest is not None:
                manifest["authority"]["status"] = record["to_status"]
                manifest["authority"].setdefault("promotion_events", []).append(
                    {"event_type": record["event_type"],
                     "recorded_at": record["recorded_at"],
                     "record_ref": record["record_id"]}
                )
            return record

        def authorized(self, cid):
            return self.status.get(cid) == "authorized"

        def record_evidence(self, evidence):
            self.evidence.append(evidence)
            return evidence["evidence_id"]

    class FakeExecutor:
        def __call__(self, graph, input_value):
            family_of = {
                "data.string.normalize_email_list": lambda v: FAMILIES[
                    "data.string.normalize_email_list"
                ]["reference"](v),
            }

            class R:
                status = "ok"
                error = None
                node_evaluations = 3
                duration_ms = 0.1

                def __init__(self, output):
                    self.output = output

            task_type = graph.get("_task_type", "data.string.normalize_email_list")
            return R(family_of.get(task_type, lambda v: {"normalized": []})(input_value))

    def fake_compile(trace, *, opset_signatures=None):
        # Mirrors the real compiler's config-shape validation (the E10
        # failure class): higher-order configs must be {"op": ..., "config"?}.
        for s in trace["steps"]:
            if s["op"] in ("list.map", "list.filter"):
                cfg = s.get("config", {})
                extra = sorted(set(cfg) - {"op", "config"})
                if extra:
                    raise ValueError(
                        f"compile failed: node {s['step_id']}: config must "
                        f"be {{\"op\": <op>, \"config\": {{...}}?}} — "
                        f"unexpected keys: {extra}"
                    )
        return {
            "ir_version": "1.0.0",
            "opset_version": "1.0.0",
            "nodes": [
                {"node_id": s["step_id"], "op": s["op"], "inputs": s["inputs"],
                 **({"config": s["config"]} if s.get("config") else {})}
                for s in trace["steps"]
            ],
            "output_binding": trace["output_binding"],
        }

    def fake_validate(graph, **kwargs):
        return []

    def fake_graph_digest(graph):
        from verge.hashing import digest_json

        return digest_json(graph)

    def fake_static(graph, **kw):
        return {
            "evidence_id": "e" * 64, "capability_id": None, "graph_ref": "f" * 64,
            "kind": "static", "verdict": "pass",
            "cases": {"count": 0, "seed": None, "generator": "none"},
            "outcome": {"passed": 1, "failed": 0, "errors": 0},
            "verifier": {"identity": "stub", "kind": "unit-test",
                         "independence_claim": "stub"},
            "claim_scope": "stub static", "artifacts": [],
            "created_at": NOW,
        }

    def fake_property(graph, task, **kw):
        ev = fake_static(graph)
        ev["kind"] = "property"
        ev["cases"] = {"count": 30, "seed": 0, "generator": "stub"}
        return ev

    def fake_differential(graph, reference, task, **kw):
        ev = fake_static(graph)
        ev["kind"] = "differential"
        ev["cases"] = {"count": 30, "seed": 0, "generator": "stub"}
        return ev

    def fake_gates(evidences, policy=None):
        return {"satisfied": ["static", "property", "differential"],
                "unsatisfied": [], "ok": True}

    return {
        "registry": FakeRegistry(),
        "executor": FakeExecutor(),
        "compile": fake_compile,
        "validate": fake_validate,
        "graph_digest": fake_graph_digest,
        "static": fake_static,
        "prop": fake_property,
        "diff": fake_differential,
        "gates": fake_gates,
    }


def make_engine(st, backend=None):
    from verge.backends import make_alpha
    from verge.economics import CostLedger
    from verge.engine import VergeEngine

    return VergeEngine(
        registry=st["registry"],
        backend=backend or make_alpha(),
        compile_trace=st["compile"],
        graph_validator=st["validate"],
        graph_digest=st["graph_digest"],
        executor=st["executor"],
        run_static=st["static"],
        run_property=st["prop"],
        run_differential=st["diff"],
        evaluate_gates=st["gates"],
        cost_ledger=CostLedger(),
    )


def test_novel_task_full_journey():
    st = stubs()
    engine = make_engine(st)
    task = make_task("data.string.normalize_email_list",
                     {"emails": ["  Alice@Example.COM "]})
    result = engine.submit(task, now=NOW, seed=0)
    assert result.status == "ok"
    assert result.output == {"normalized": ["alice@example.com"]}
    assert result.llm_calls == 1
    assert result.capability_id
    assert result.created_capability is True


def test_second_identical_task_uses_registry_with_zero_llm():
    st = stubs()
    engine = make_engine(st)
    task = make_task("data.string.normalize_email_list",
                     {"emails": ["  Alice@Example.COM "]})
    engine.submit(task, now=NOW, seed=0)
    result2 = engine.submit(task, now=NOW, seed=0)
    assert result2.status == "ok"
    assert result2.llm_calls == 0
    assert result2.lane == "registry"
    assert result2.created_capability is False
    assert result2.capability_id == result2.capability_id


def test_invalid_task_contract_is_rejected():
    st = stubs()
    engine = make_engine(st)
    bad = {"task_id": "x", "no": "contract"}
    result = engine.submit(bad, now=NOW)
    assert result.status == "rejected"
    assert "contract" in result.error.lower()
    assert result.llm_calls == 0


def test_failed_verification_blocks_admission_and_retains_negative_evidence():
    st = stubs()

    def failing_property(graph, task, **kw):
        ev = st["prop"](graph, task)
        ev["verdict"] = "fail"
        ev["outcome"] = {"passed": 28, "failed": 2, "errors": 0,
                         "failure_examples": [{"case": {}, "reason": "wrong"}]}
        return ev

    def gates_with_fail(evidences, policy=None):
        return {"satisfied": ["static"], "unsatisfied": [{"gate": "property",
                                                          "reason": "verdict fail"}],
                "ok": False}

    engine = make_engine(st)
    engine._run_property = failing_property
    engine._evaluate_gates = gates_with_fail
    task = make_task("data.string.normalize_email_list",
                     {"emails": ["  Alice@Example.COM "]})
    result = engine.submit(task, now=NOW, seed=0)
    assert result.status == "error"
    assert st["registry"].manifests == {}  # nothing admitted
    assert st["registry"].evidence  # negative evidence retained


def test_schema_drift_misses_signature_and_falls_to_generative():
    st = stubs()
    engine = make_engine(st)
    task = make_task("data.string.normalize_email_list",
                     {"emails": ["a@b.com"]})
    engine.submit(task, now=NOW, seed=0)
    # A CONSISTENT drifted task: the input satisfies the new schema, but the
    # signature (schema digest) no longer matches the registered capability.
    drifted = make_task("data.string.normalize_email_list",
                        {"emails": ["a@b.com"], "extra": "x"})
    drifted["input_schema"] = {
        "type": "object", "required": ["emails", "extra"],
        "properties": {"emails": {"type": "array", "items": {"type": "string"}},
                       "extra": {"type": "string"}},
    }
    result = engine.submit(drifted, now=NOW, seed=0)
    assert result.lane == "generative"
    assert result.llm_calls == 1


def test_revoked_capability_falls_back_to_generative():
    st = stubs()
    engine = make_engine(st)
    task = make_task("data.string.normalize_email_list",
                     {"emails": ["  Alice@Example.COM "]})
    engine.submit(task, now=NOW, seed=0)
    # revoke everything authorized
    for cid in list(st["registry"].status):
        st["registry"].status[cid] = "revoked"
    st["registry"].promotions.append({"event_type": "revoke"})
    result = engine.submit(task, now=NOW, seed=0)
    assert result.lane == "generative"
    assert result.llm_calls == 1


def test_costs_are_recorded_per_phase():
    st = stubs()
    engine = make_engine(st)
    task = make_task("data.string.normalize_email_list",
                     {"emails": ["  Alice@Example.COM "]})
    engine.submit(task, now=NOW, seed=0)
    components = {e["component"] for e in engine.cost_ledger.snapshot()}
    assert {"classify", "llm_solve", "compile", "verify", "execute"} <= components


def test_cost_per_verified_task_available():
    st = stubs()
    engine = make_engine(st)
    task = make_task("data.string.normalize_email_list",
                     {"emails": ["  Alice@Example.COM "]})
    engine.submit(task, now=NOW, seed=0)
    cpvt = engine.cost_ledger.cost_per_verified_task()
    assert cpvt["verified_tasks"] == 1
    assert cpvt["cost_ms_per_verified_task"] > 0


def test_engine_is_deterministic_for_fixed_inputs():
    st1, st2 = stubs(), stubs()
    task = make_task("data.string.normalize_email_list",
                     {"emails": ["  Alice@Example.COM "]})
    r1 = make_engine(st1).submit(task, now=NOW, seed=0)
    r2 = make_engine(st2).submit(task, now=NOW, seed=0)
    assert r1.capability_id == r2.capability_id
    assert r1.output == r2.output


def test_injected_authorization_check_overrides_projection():
    st = stubs()
    engine = make_engine(st)
    task = make_task("data.string.normalize_email_list",
                     {"emails": ["  Alice@Example.COM "]})
    engine.submit(task, now=NOW, seed=0)
    # Ledger-authoritative-style check that denies everything (simulating a
    # revoked-everywhere ledger): registry lane must be bypassed.
    engine._authorization_check = lambda cid: False
    result = engine.submit(task, now=NOW, seed=0)
    assert result.lane == "generative"
    assert result.llm_calls == 1


def test_selection_policy_picks_among_authorized():
    st = stubs()
    engine = make_engine(st)
    task = make_task("data.string.normalize_email_list",
                     {"emails": ["  Alice@Example.COM "]})
    engine.submit(task, now=NOW, seed=0)
    # Inject a policy that would pick the LAST sorted capability (only one
    # exists, but the seam must be exercised and honored).
    engine._selection_policy = lambda matches: matches[-1]
    result = engine.submit(task, now=NOW, seed=0)
    assert result.status == "ok"
    assert result.lane == "registry"


def _revoke_all(st, reason="test revocation"):
    from verge.hashing import digest_json

    for cid in list(st["registry"].status):
        body = {
            "capability_id": cid,
            "event_type": "revoke",
            "from_status": "authorized",
            "to_status": "revoked",
            "evidence": {"evidence_ids": [], "policy_id": "policy:default@1",
                         "satisfied_gates": []},
            "reason": reason,
            "authority": {"principal": "human:test", "method": "human-approval"},
            "recorded_at": NOW,
        }
        st["registry"].update_authority({"record_id": digest_json(body), **body})


def test_permanent_revocation_blocks_reactivation():
    st = stubs()
    # FakeRegistry with revocation-class support (P4-A seam).
    st["registry"].revocation_class = lambda cid: "permanent"
    engine = make_engine(st)
    task = make_task("data.string.normalize_email_list",
                     {"emails": ["  Alice@Example.COM "]})
    engine.submit(task, now=NOW, seed=0)
    _revoke_all(st, "permanent-class revocation")
    result = engine.submit(task, now=NOW, seed=0)
    assert result.status == "error"
    assert "permanent" in (result.error or "").lower()
    assert result.llm_calls == 1  # the backend ran; admission was refused


def test_advisory_revocation_still_reactivates():
    st = stubs()
    st["registry"].revocation_class = lambda cid: "advisory"
    engine = make_engine(st)
    task = make_task("data.string.normalize_email_list",
                     {"emails": ["  Alice@Example.COM "]})
    engine.submit(task, now=NOW, seed=0)
    _revoke_all(st, "advisory revocation")
    result = engine.submit(task, now=NOW, seed=0)
    assert result.status == "ok"  # re-derived, re-verified, reactivated
    assert result.llm_calls == 1


def test_backend_without_oracle_skips_differential_admits_but_holds_authorization():
    """Real-model backends have no reference oracle; the engine still
    admits on static+property evidence (differential is not a required
    gate for ADMISSION) — the oracle seam (family/task ground truth) is
    injected by wiring. But with no oracle the differential tier never ran
    and only SUBMITTER-DECLARED acceptance remains, so authorization is
    now HELD (audit R-20) rather than policy-automatic. Known families get
    their family oracle through wiring; the oracle-present control lives
    in test_engine_authorization_hold.py."""
    st = stubs()

    class NoOracleBackend:
        def identity(self):
            return {"identity": "real:mock", "kind": "real-api"}

        def solve(self, task, *, seed=0, now=None):
            alpha = __import__("verge.backends", fromlist=["make_alpha"]).make_alpha()
            return alpha.solve(task, seed=seed, now=now)

        reference = None  # real models have no oracle

    engine = make_engine(st, backend=NoOracleBackend())
    task = make_task("data.string.normalize_email_list",
                     {"emails": ["  Alice@Example.COM "]})
    result = engine.submit(task, now=NOW, seed=0)
    assert result.created_capability is True
    assert result.status == "held"
    assert result.authorization_held is True
    # Differential evidence absent; property evidence present — check the
    # ADMITTED manifest's verification record.
    manifest = st["registry"].manifests[result.capability_id]
    kinds = {v["kind"] for v in manifest["verification"]}
    assert "property" in kinds
    assert "differential" not in kinds
    # Held at qualified: executable nowhere.
    assert st["registry"].status[result.capability_id] == "qualified"
    assert st["registry"].authorized(result.capability_id) is False


def test_promotion_flow_qualifies_then_authorizes():
    st = stubs()
    engine = make_engine(st)
    task = make_task("data.string.normalize_email_list",
                     {"emails": ["  Alice@Example.COM "]})
    engine.submit(task, now=NOW, seed=0)
    events = [p["event_type"] for p in st["registry"].promotions]
    assert events == ["qualify", "authorize"]
    cid = next(iter(st["registry"].manifests))
    assert st["registry"].authorized(cid) is True
