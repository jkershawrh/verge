"""TDD — refusal paths must report the LLM calls that actually ran.

The bounded repair loop spends backend calls BEFORE any admission
attempt; a refusal that fires AFTER those repairs (the permanent-
revocation blacklist, registry transition errors) hardcodes
``llm_calls=1``, understating the project's own headline cost metric —
total cost per successfully verified task — for every repaired-then-
refused submission. Found by the 2026-12-09 deep analysis (technical
finding 9). Red-first: both tests observe ``llm_calls == 1`` in truth.
"""

import pytest

pytestmark = pytest.mark.unit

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
    """Minimal fakes matching the frozen component APIs (the shared
    test_engine fixture set, trimmed to what these tests exercise)."""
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
                return cid
            self.manifests[cid] = manifest
            self.status[cid] = "candidate"
            self.graphs[manifest["implementation"]["graph_ref"]] = graph
            return cid

        def get(self, cid):
            return self.manifests.get(cid)

        def get_graph(self, graph_digest):
            return self.graphs.get(graph_digest)

        def find_by_signature(self, task_type, input_schema, output_schema):
            return list(self.manifests.values())

        def update_authority(self, record):
            self.promotions.append(record)
            self.status[record["capability_id"]] = record["to_status"]
            # The manifest projection must move with the ledger (the
            # engine reads current status through registry.get()).
            manifest = self.manifests.get(record["capability_id"])
            if manifest is not None:
                manifest["authority"]["status"] = record["to_status"]
                manifest["authority"].setdefault(
                    "promotion_events", []
                ).append(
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
            from verge.backends.families import FAMILIES

            class R:
                status = "ok"
                error = None
                node_evaluations = 3
                duration_ms = 0.1

                def __init__(self, output):
                    self.output = output

            fam = FAMILIES["data.string.normalize_email_list"]
            return R(fam["reference"](input_value))

    def fake_compile(trace, *, opset_signatures=None):
        for s in trace["steps"]:
            if s["op"] in ("list.map", "list.filter"):
                extra = sorted(set(s.get("config", {})) - {"op", "config"})
                if extra:
                    raise ValueError(
                        f"compile failed: node {s['step_id']}: unexpected "
                        f"config keys: {extra}"
                    )
        return {
            "ir_version": "1.0.0",
            "opset_version": "1.0.0",
            "nodes": [
                {"node_id": s["step_id"], "op": s["op"], "inputs": s["inputs"]}
                for s in trace["steps"]
            ],
            "output_binding": trace["output_binding"],
        }

    def fake_static(graph, **kw):
        return {
            "evidence_id": "e" * 64, "capability_id": None,
            "graph_ref": "f" * 64, "kind": "static", "verdict": "pass",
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

    from verge.hashing import digest_json

    return {
        "registry": FakeRegistry(),
        "executor": FakeExecutor(),
        "compile": fake_compile,
        "validate": lambda graph, **kw: [],
        "graph_digest": lambda graph: digest_json(graph),
        "static": fake_static,
        "prop": fake_property,
        "diff": fake_differential,
        "gates": fake_gates,
    }


def make_engine(st, backend=None):
    from verge.economics import CostLedger
    from verge.engine import VergeEngine

    return VergeEngine(
        registry=st["registry"],
        backend=backend,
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


class StatefulRepairBackend:
    """First solve returns the real simulated-alpha trace (the baseline
    submit succeeds normally); every later solve returns a trace that
    FAILS COMPILE, forcing the bounded repair loop to spend one round —
    ``repair()`` returns the good trace — before the admission attempt,
    so any subsequent refusal fires with ``repairs == 1`` consumed."""

    def __init__(self):
        from verge.backends.simulated import make_alpha

        self._alpha = make_alpha()
        self.solves = 0

    def identity(self):
        return self._alpha.identity()

    def reference(self, task_type, input_value):
        return self._alpha.reference(task_type, input_value)

    def solve(self, task, *, seed=0, now=None):
        self.solves += 1
        if self.solves == 1:
            return self._alpha.solve(task, seed=seed, now=now)
        return {
            "trace_id": "bad-trace-0000",
            "model": self._alpha.identity(),
            "task_digest": "0" * 64,
            "steps": [{
                "step_id": "s0", "op": "list.map",
                "inputs": {"l": {"literal": []}},
                "config": {"unexpected_key": True},
            }],
            "output_binding": {"ref": "$s0"},
            "cost": {"llm_calls": 1, "llm_tokens_in": 10,
                     "llm_tokens_out": 5},
            "created_at": NOW,
        }

    def repair(self, task, trace, feedback, *, seed=0, now=None):
        return self._alpha.solve(task, seed=seed, now=now)


def _revoke_all(st):
    from verge.hashing import digest_json

    for cid in list(st["registry"].status):
        body = {
            "capability_id": cid,
            "event_type": "revoke",
            "from_status": "authorized",
            "to_status": "revoked",
            "evidence": {"evidence_ids": [], "policy_id": "policy:default@1",
                         "satisfied_gates": []},
            "reason": "test revocation",
            "authority": {"principal": "human:test",
                          "method": "human-approval"},
            "recorded_at": NOW,
        }
        st["registry"].update_authority({"record_id": digest_json(body),
                                         **body})


TASK_INPUT = {"emails": ["  Alice@Example.COM "]}


def test_permanent_revocation_refusal_counts_repair_llm_calls():
    """The blacklist refusal fires AFTER the repair loop spent a second
    backend call; reporting ``llm_calls=1`` understates the real cost of
    the refused (and therefore unverified-in-vein) submission."""
    st = stubs()
    st["registry"].revocation_class = lambda cid: "permanent"
    engine = make_engine(st, backend=StatefulRepairBackend())
    task = make_task("data.string.normalize_email_list", TASK_INPUT)

    first = engine.submit(task, now=NOW, seed=0)
    assert first.status == "ok"  # baseline: fixtures work, repairs == 0

    _revoke_all(st)
    result = engine.submit(task, now=NOW, seed=0)
    assert result.status == "error"
    assert "permanent" in (result.error or "").lower()
    assert result.llm_calls == 2, (
        f"refusal after one repair round reported llm_calls="
        f"{result.llm_calls}; the solve + the repair both ran and must "
        "both be counted"
    )


def test_registry_error_refusal_counts_repair_llm_calls():
    """A registry illegal-transition ValueError degraded to an error
    result must carry the repair-loop cost exactly like the success and
    held paths do (``1 + repairs``), not the hardcoded ``1``."""
    st = stubs()
    engine = make_engine(st, backend=StatefulRepairBackend())
    task = make_task("data.string.normalize_email_list", TASK_INPUT)

    first = engine.submit(task, now=NOW, seed=0)
    assert first.status == "ok"

    _revoke_all(st)  # revoked → next submit takes the generative lane

    def _boom(record):
        raise ValueError("illegal transition: test")

    st["registry"].update_authority = _boom
    result = engine.submit(task, now=NOW, seed=0)
    assert result.status == "error"
    assert "illegal transition: test" in (result.error or "")
    assert result.llm_calls == 2, (
        f"ValueError refusal after one repair round reported llm_calls="
        f"{result.llm_calls}; solve + repair both ran and must be counted"
    )
