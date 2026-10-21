"""TDD — governance hardening from adversarial findings.

Each test reproduces a BYPASSED probe from experiments/adversarial/REPORT.md
against the pre-fix code (observed red), then pins the fixed behavior:

1. Authorization evidence must be BOUND to the capability's graph (forged /
   reused evidence with a foreign graph_ref must not authorize).
2. Reactivation requires FRESH evidence (created at/after the revocation) —
   stale evidence must not resurrect a revoked capability.
3. get_graph must re-hash content on read (a swapped graphs/<digest>.json
   must never be served).
4. Engine intake must reject non-canonical-JSON inputs (NaN/sets) with a
   clean EngineResult instead of raising.
5. Engine intake must reject inputs that violate the task's own declared
   schema.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

GOLDEN_GRAPH = json.loads(
    (Path(__file__).resolve().parents[2]
     / "contracts" / "examples" / "graph.valid.json").read_text()
)
NOW = "2026-10-21T00:00:00Z"
LATER = "2026-10-21T00:10:00Z"


def _evidence(graph_ref, *, verdict="pass", kind="property", created_at=NOW):
    from verge.hashing import digest_json

    body = {
        "capability_id": None,
        "graph_ref": graph_ref,
        "kind": kind,
        "verdict": verdict,
        "cases": {"count": 30, "seed": 0, "generator": "test"},
        "outcome": {"passed": 30, "failed": 0, "errors": 0},
        "verifier": {"identity": "test", "kind": "unit-test",
                     "independence_claim": "test"},
        "claim_scope": "test scope",
        "artifacts": [],
        "created_at": created_at,
    }
    return {"evidence_id": digest_json(body), **body}


def _manifest(task_type="data.list.sort_words", graph_ref=None):
    from verge.hashing import digest_json

    graph_ref = graph_ref or digest_json(GOLDEN_GRAPH)
    body = {
        "version": 1,
        "name": f"compiled:{task_type}",
        "task_signature": {
            "task_type": task_type,
            "input_schema_digest": digest_json({"type": "object"}),
            "output_schema_digest": digest_json({"type": "object"}),
        },
        "input_schema": {"type": "object"},
        "output_schema": {"type": "object"},
        "semantics": {"description": "hardening fixture", "preconditions": [],
                      "postconditions": []},
        "dependencies": [],
        "permissions": {"side_effects": "none", "network": False,
                        "filesystem": False},
        "implementation": {"kind": "graph", "graph_ref": graph_ref,
                           "opset_version": "1.0.0",
                           "implementation_digest": graph_ref},
        "verification": [],
        "performance_profile": None,
        "authority": {"status": "candidate", "promotion_events": []},
        "provenance": {"created_by": "test", "created_at": NOW,
                       "trace_ref": None, "experiment_id": None},
    }
    return {"capability_id": digest_json(body), **body}


def _promotion(cid, event_type, from_s, to_s, evidence_ids, recorded_at=NOW):
    from verge.hashing import digest_json

    body = {
        "capability_id": cid,
        "event_type": event_type,
        "from_status": from_s,
        "to_status": to_s,
        "evidence": {"evidence_ids": evidence_ids,
                     "policy_id": "policy:default@1",
                     "satisfied_gates": ["static", "property>=30-cases"]},
        "reason": "hardening test",
        "authority": {"principal": "policy:default@1",
                      "method": "policy-automatic"},
        "recorded_at": recorded_at,
    }
    return {"record_id": digest_json(body), **body}


def _authorized_registry(tmp_path, *, evidence=None):
    from verge.hashing import digest_json
    from verge.registry import CapabilityRegistry

    registry = CapabilityRegistry(tmp_path)
    graph_ref = digest_json(GOLDEN_GRAPH)
    ev = evidence or _evidence(graph_ref)
    manifest = _manifest(graph_ref=graph_ref)
    cid = registry.admit(manifest, GOLDEN_GRAPH, [ev])
    registry.update_authority(
        _promotion(cid, "qualify", "candidate", "qualified", [ev["evidence_id"]]))
    registry.update_authority(
        _promotion(cid, "authorize", "qualified", "authorized",
                   [ev["evidence_id"]]))
    return registry, cid, graph_ref, ev


def test_authorize_rejects_evidence_bound_to_different_graph(tmp_path):
    """Adversarial B5: evidence-id reuse across capabilities — evidence
    passing for graph B must not authorize a capability for graph A."""
    from verge.hashing import digest_json

    registry, cid, graph_ref, _ = _authorized_registry(tmp_path)
    other_graph = dict(GOLDEN_GRAPH)
    other_graph["nodes"] = GOLDEN_GRAPH["nodes"] + [
        {"node_id": "nx", "op": "core.identity",
         "inputs": {"value": {"ref": "$n2"}}}
    ]
    foreign = _evidence(digest_json(other_graph))
    registry.record_evidence(foreign)
    # A second capability, same signature family, DIFFERENT graph — armed
    # with evidence that passed for the FIRST capability's graph.
    manifest_b = _manifest(task_type="data.string.upper_join",
                           graph_ref=digest_json(other_graph))
    cid_b = registry.admit(manifest_b, other_graph, [foreign])
    foreign = _evidence(graph_ref)  # bound to capability A's graph
    registry.record_evidence(foreign)
    with pytest.raises(ValueError, match="graph"):
        registry.update_authority(
            _promotion(cid_b, "qualify", "candidate", "qualified",
                       [foreign["evidence_id"]]))
        registry.update_authority(
            _promotion(cid_b, "authorize", "qualified", "authorized",
                       [foreign["evidence_id"]]))


def test_control_authorize_with_bound_evidence_still_works(tmp_path):
    registry, cid, _, ev = _authorized_registry(tmp_path)
    assert registry.authorized(cid) is True  # control: legit flow intact


def test_reactivate_rejects_stale_evidence(tmp_path):
    """Adversarial B6: reactivation must require evidence created at/after
    the revocation — evidence from before the revoke cannot resurrect."""
    registry, cid, graph_ref, ev = _authorized_registry(tmp_path)
    # Revoke LATER than the evidence's creation.
    registry.update_authority(
        _promotion(cid, "revoke", "authorized", "revoked", [],
                   recorded_at=LATER))
    with pytest.raises(ValueError, match="stale|fresh"):
        registry.update_authority(
            _promotion(cid, "reactivate", "revoked", "candidate",
                       [ev["evidence_id"]], recorded_at=LATER))


def test_reactivate_accepts_fresh_evidence(tmp_path):
    registry, cid, graph_ref, _ = _authorized_registry(tmp_path)
    registry.update_authority(
        _promotion(cid, "revoke", "authorized", "revoked", [],
                   recorded_at=LATER))
    fresh = _evidence(graph_ref, created_at=LATER)
    registry.record_evidence(fresh)
    registry.update_authority(
        _promotion(cid, "reactivate", "revoked", "candidate",
                   [fresh["evidence_id"]], recorded_at=LATER))
    registry.update_authority(
        _promotion(cid, "qualify", "candidate", "qualified",
                   [fresh["evidence_id"]], recorded_at=LATER))
    assert registry.authorized(cid) is False  # qualified, not yet authorized


def test_get_graph_detects_content_swap(tmp_path):
    """Adversarial B3-adjacent: a swapped graphs/<digest>.json must not be
    served — the content digest must match the filename on every read."""
    registry, cid, graph_ref, _ = _authorized_registry(tmp_path)
    path = registry.graphs_dir / f"{graph_ref}.json"
    tampered = dict(GOLDEN_GRAPH)
    tampered["opset_version"] = "9.9.9"
    path.write_text(json.dumps(tampered))
    assert registry.get_graph(graph_ref) is None


def _minimal_engine():
    from verge.engine import VergeEngine

    return VergeEngine(
        registry=type("R", (), {"authorized": lambda s, c: False})(),
        backend=object(),
        compile_trace=lambda t: {},
        graph_validator=lambda g: [],
        graph_digest=lambda g: "0" * 64,
        executor=lambda g, i: None,
        run_static=lambda **kw: {},
        run_property=lambda **kw: {},
        run_differential=lambda **kw: {},
        evaluate_gates=lambda e, policy=None: {"ok": True, "satisfied": [],
                                               "unsatisfied": []},
    )


def _base_task():
    from verge.backends.families import FAMILIES

    fam = FAMILIES["data.string.normalize_email_list"]
    return {
        "task_id": "hard0000-0000-4000-8000-000000000000",
        "task_type": "data.string.normalize_email_list",
        "contract_version": "1.0.0",
        "input": dict(fam["example_input"]),
        "input_schema": fam["input_schema"],
        "output_schema": fam["output_schema"],
        "acceptance": {
            "properties": [],
            "test_cases": [{"name": "e", "input": fam["example_input"]}],
        },
        "provenance": {"origin": "test", "created_at": NOW},
    }


def test_registry_authorized_is_ledger_authoritative(tmp_path):
    """Adversarial B1-adjacent: even WITHOUT the engine-side injected check,
    registry.authorized() must not trust a tampered projection — the ledger
    decides executability."""
    registry, cid, graph_ref, _ = _authorized_registry(tmp_path)
    registry.update_authority(
        _promotion(cid, "revoke", "authorized", "revoked", []))
    # Tamper the projection back to authorized.
    path = registry.capabilities_dir / f"{cid}.json"
    manifest = json.loads(path.read_text())
    manifest["authority"]["status"] = "authorized"
    path.write_text(json.dumps(manifest))
    assert registry.get(cid)["authority"]["status"] == "authorized"  # tampered
    assert registry.authorized(cid) is False  # ledger disagrees and wins


def test_engine_rejects_non_canonical_json_input():
    """Adversarial E-series: NaN input must be rejected cleanly, not raise."""
    task = _base_task()
    task["input"] = {"emails": [float("nan")]}
    result = _minimal_engine().submit(task, now=NOW)
    assert result.status == "rejected"
    assert "canonical" in (result.error or "").lower()


def test_engine_rejects_input_violating_its_own_schema():
    """Adversarial PARTIAL: intake must validate input against the task's
    declared schema before any pipeline work."""
    task = _base_task()
    task["input"] = {"emails": "not-a-list"}
    result = _minimal_engine().submit(task, now=NOW)
    assert result.status == "rejected"
    assert "schema" in (result.error or "").lower()
