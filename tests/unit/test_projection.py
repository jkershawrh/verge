"""TDD — ledger-authoritative authority state (projection verification).

Red-first. The promotion ledger is the source of truth; capability manifests
are rebuildable projections (D-010). A tampered projection must never
override the ledger: `ledger_authoritative_status` replays promotion records
for a capability and returns the final status; `projection_is_sound` checks
the manifest agrees with the replay.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

GOLDEN_GRAPH = json.loads(
    (Path(__file__).resolve().parents[2] / "contracts" / "examples" / "graph.valid.json").read_text()
)


def _evidence(eid, kind="property", verdict="pass"):
    return {
        "evidence_id": eid,
        "capability_id": None,
        "graph_ref": "0" * 64,
        "kind": kind,
        "verdict": verdict,
        "cases": {"count": 30, "seed": 0, "generator": "test"},
        "outcome": {"passed": 30, "failed": 0, "errors": 0},
        "verifier": {"identity": "test", "kind": "unit-test",
                     "independence_claim": "test"},
        "claim_scope": "test scope",
        "artifacts": [],
        "created_at": "2026-10-21T00:00:00Z",
    }


def _manifest(cid, task_type="data.list.reverse_words"):
    return {
        "capability_id": cid,
        "version": 1,
        "name": f"compiled:{task_type}",
        "task_signature": {
            "task_type": task_type,
            "input_schema_digest": "1" * 64,
            "output_schema_digest": "2" * 64,
        },
        "input_schema": {"type": "object"},
        "output_schema": {"type": "object"},
        "semantics": {"description": "test", "preconditions": [],
                      "postconditions": []},
        "dependencies": [],
        "permissions": {"side_effects": "none", "network": False,
                        "filesystem": False},
        "implementation": {"kind": "graph", "graph_ref": "0" * 64,
                           "opset_version": "1.0.0",
                           "implementation_digest": "0" * 64},
        "verification": [],
        "performance_profile": None,
        "authority": {"status": "candidate", "promotion_events": []},
        "provenance": {"created_by": "test", "created_at": "2026-10-21T00:00:00Z",
                       "trace_ref": None, "experiment_id": None},
    }


def _promotion(cid, event_type, from_s, to_s, evidence_ids, rid):
    return {
        "record_id": rid,
        "capability_id": cid,
        "event_type": event_type,
        "from_status": from_s,
        "to_status": to_s,
        "evidence": {"evidence_ids": evidence_ids, "policy_id": "policy:default@1",
                     "satisfied_gates": ["static"]},
        "reason": "test",
        "authority": {"principal": "policy:default@1",
                      "method": "policy-automatic"},
        "recorded_at": "2026-10-21T00:00:00Z",
    }


@pytest.fixture()
def set_up(tmp_path):
    from verge.registry import CapabilityRegistry

    registry = CapabilityRegistry(tmp_path)
    ev = _evidence("a" * 64)
    manifest = _manifest("b" * 64)
    # graph_ref must bind: use the golden graph's real digest
    from verge.hashing import digest_json

    manifest["implementation"]["graph_ref"] = digest_json(GOLDEN_GRAPH)
    manifest["implementation"]["implementation_digest"] = digest_json(GOLDEN_GRAPH)
    cid = registry.admit(manifest, GOLDEN_GRAPH, [ev])
    registry.update_authority(_promotion(cid, "qualify", "candidate", "qualified",
                                         [ev["evidence_id"]], "c" * 64))
    registry.update_authority(_promotion(cid, "authorize", "qualified", "authorized",
                                         [ev["evidence_id"]], "d" * 64))
    registry.update_authority(_promotion(cid, "revoke", "authorized", "revoked",
                                         [], "e" * 64))
    return registry, cid


def test_ledger_replay_recovers_final_status(set_up):
    from verge.engine.projection import ledger_authoritative_status

    registry, cid = set_up
    assert ledger_authoritative_status(registry, cid) == "revoked"


def test_ledger_replay_on_never_promoted_capability(set_up, tmp_path):
    from verge.engine.projection import ledger_authoritative_status
    from verge.hashing import digest_json
    from verge.registry import CapabilityRegistry

    registry, cid = set_up
    fresh = CapabilityRegistry(tmp_path / "fresh")
    manifest = _manifest("f" * 64)
    manifest["implementation"]["graph_ref"] = digest_json(GOLDEN_GRAPH)
    manifest["implementation"]["implementation_digest"] = digest_json(GOLDEN_GRAPH)
    fresh_cid = fresh.admit(manifest, GOLDEN_GRAPH, [_evidence("9" * 64)])
    assert ledger_authoritative_status(fresh, fresh_cid) == "candidate"


def test_tampered_projection_is_detected_against_ledger(set_up):
    from verge.engine.projection import projection_is_sound

    registry, cid = set_up
    # Tamper: flip the projection's status back to authorized after revocation.
    manifest_path = registry.root / "capabilities" / f"{cid}.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["authority"]["status"] = "authorized"
    manifest_path.write_text(json.dumps(manifest))
    assert registry.get(cid)["authority"]["status"] == "authorized"  # tampered read
    assert projection_is_sound(registry, cid) is False  # ledger disagrees


def test_sound_projection_passes(set_up):
    from verge.engine.projection import projection_is_sound

    registry, cid = set_up
    assert projection_is_sound(registry, cid) is True
