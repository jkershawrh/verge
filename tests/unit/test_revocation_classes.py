"""TDD — revocation classes (R-13 remediation): advisory vs permanent.

Red-first. A permanently-revoked capability is content-blacklisted: it can
never reactivate, and its content (the capability_id is the content digest)
is refused re-admission by ``admit`` — the idempotent-admit path must refuse
rather than silently return the id. Advisory revocation (the default, and
the pre-existing D-011 behavior) keeps the ledger-recorded reactivation
path: identical content re-derived after revocation reactivates under
fresh verification evidence.

The revocation class lives in the promotion ledger (source of truth,
D-010); ``revocation_class`` replays the ledger, so the verdict survives
registry restarts and never trusts the manifest projection.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
GOLDEN_GRAPH = json.loads(
    (REPO / "contracts" / "examples" / "graph.valid.json").read_text()
)
NOW = "2026-10-21T00:00:00Z"


def _evidence(kind="property", verdict="pass"):
    from verge.hashing import digest_json

    body = {
        "capability_id": None,
        "graph_ref": digest_json(GOLDEN_GRAPH),
        "kind": kind,
        "verdict": verdict,
        "cases": {"count": 30, "seed": 0, "generator": "test"},
        "outcome": {"passed": 30, "failed": 0, "errors": 0},
        "verifier": {"identity": "test", "kind": "unit-test",
                     "independence_claim": "test"},
        "claim_scope": "test scope",
        "artifacts": [],
        "created_at": NOW,
    }
    return {"evidence_id": digest_json(body), **body}


def _manifest(task_type="data.list.reverse_words"):
    from verge.hashing import digest_json

    body = {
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
        "implementation": {"kind": "graph", "graph_ref": digest_json(GOLDEN_GRAPH),
                           "opset_version": "1.0.0",
                           "implementation_digest": digest_json(GOLDEN_GRAPH)},
        "verification": [],
        "performance_profile": None,
        "authority": {"status": "candidate", "promotion_events": []},
        "provenance": {"created_by": "test", "created_at": NOW,
                       "trace_ref": None, "experiment_id": None},
    }
    return {"capability_id": digest_json(body), **body}


def _promotion(cid, event_type, from_s, to_s, evidence_ids,
               revocation_class=None):
    """Promotion record with REAL digests (the store enforces bindings).

    ``revocation_class`` rides the body, so the record_id binding covers
    it. Pass None to omit the field entirely — the record shape used
    before the contract grew the optional field.
    """
    from verge.hashing import digest_json

    body = {
        "capability_id": cid,
        "event_type": event_type,
        "from_status": from_s,
        "to_status": to_s,
        "evidence": {"evidence_ids": evidence_ids,
                     "policy_id": "policy:default@1",
                     "satisfied_gates": ["static"]},
        "reason": "test",
        "authority": {"principal": "policy:default@1",
                      "method": "policy-automatic"},
        "recorded_at": NOW,
    }
    if revocation_class is not None:
        body["revocation_class"] = revocation_class
    return {"record_id": digest_json(body), **body}


@pytest.fixture()
def authorized_capability(tmp_path):
    """A real registry holding one admitted + authorized capability."""
    from verge.registry import CapabilityRegistry

    registry = CapabilityRegistry(tmp_path)
    ev = _evidence()
    manifest = _manifest()
    cid = registry.admit(manifest, GOLDEN_GRAPH, [ev])
    registry.update_authority(_promotion(cid, "qualify", "candidate", "qualified",
                                         [ev["evidence_id"]]))
    registry.update_authority(_promotion(cid, "authorize", "qualified", "authorized",
                                         [ev["evidence_id"]]))
    return registry, cid, manifest, ev


# -- revocation_class replay -------------------------------------------------


def test_never_revoked_revocation_class_is_empty(authorized_capability):
    registry, cid, _, _ = authorized_capability
    assert registry.revocation_class(cid) == ""


def test_revocation_class_unknown_capability_is_empty(tmp_path):
    from verge.registry import CapabilityRegistry

    registry = CapabilityRegistry(tmp_path)
    assert registry.revocation_class("b" * 64) == ""


def test_advisory_revoke_reports_advisory(authorized_capability):
    registry, cid, _, _ = authorized_capability
    registry.update_authority(_promotion(cid, "revoke", "authorized", "revoked",
                                         [], revocation_class="advisory"))
    assert registry.revocation_class(cid) == "advisory"


def test_revoke_without_class_defaults_to_advisory(authorized_capability):
    # The pre-contract-change record shape (field absent) is advisory.
    registry, cid, _, _ = authorized_capability
    registry.update_authority(_promotion(cid, "revoke", "authorized", "revoked", []))
    assert registry.revocation_class(cid) == "advisory"


def test_permanent_revoke_reports_permanent(authorized_capability):
    registry, cid, _, _ = authorized_capability
    registry.update_authority(_promotion(cid, "revoke", "authorized", "revoked",
                                         [], revocation_class="permanent"))
    assert registry.revocation_class(cid) == "permanent"


def test_last_revoke_wins(authorized_capability):
    # Advisory first, permanent later: the LAST revoke decides.
    registry, cid, _, ev = authorized_capability
    registry.update_authority(_promotion(cid, "revoke", "authorized", "revoked",
                                         [], revocation_class="advisory"))
    registry.update_authority(_promotion(cid, "reactivate", "revoked", "candidate",
                                         [ev["evidence_id"]]))
    registry.update_authority(_promotion(cid, "qualify", "candidate", "qualified",
                                         [ev["evidence_id"]]))
    registry.update_authority(_promotion(cid, "authorize", "qualified", "authorized",
                                         [ev["evidence_id"]]))
    registry.update_authority(_promotion(cid, "revoke", "authorized", "revoked",
                                         [], revocation_class="permanent"))
    assert registry.revocation_class(cid) == "permanent"


# -- advisory revocation: D-011 behavior preserved ---------------------------


def test_advisory_revoke_reactivates(authorized_capability):
    registry, cid, _, ev = authorized_capability
    registry.update_authority(_promotion(cid, "revoke", "authorized", "revoked",
                                         [], revocation_class="advisory"))
    registry.update_authority(_promotion(cid, "reactivate", "revoked", "candidate",
                                         [ev["evidence_id"]]))
    assert registry.get(cid)["authority"]["status"] == "candidate"


def test_revoke_without_class_still_reactivates(authorized_capability):
    # Characterization: the pre-existing flow (field absent) is unchanged.
    registry, cid, _, ev = authorized_capability
    registry.update_authority(_promotion(cid, "revoke", "authorized", "revoked", []))
    registry.update_authority(_promotion(cid, "reactivate", "revoked", "candidate",
                                         [ev["evidence_id"]]))
    assert registry.get(cid)["authority"]["status"] == "candidate"


def test_advisory_revoke_keeps_idempotent_admit(authorized_capability):
    # Advisory revocation does NOT blacklist content.
    registry, cid, manifest, ev = authorized_capability
    registry.update_authority(_promotion(cid, "revoke", "authorized", "revoked",
                                         [], revocation_class="advisory"))
    assert registry.admit(manifest, GOLDEN_GRAPH, [ev]) == cid


# -- permanent revocation: content blacklist ---------------------------------


def test_permanent_revoke_blocks_reactivation(authorized_capability):
    registry, cid, _, ev = authorized_capability
    registry.update_authority(_promotion(cid, "revoke", "authorized", "revoked",
                                         [], revocation_class="permanent"))
    # The reactivate record is otherwise fully legal (correct from_status,
    # legal transition, evidence present); it must still be refused.
    with pytest.raises(ValueError, match=r"permanent revocation.*cannot reactivate"):
        registry.update_authority(_promotion(cid, "reactivate", "revoked",
                                             "candidate", [ev["evidence_id"]]))
    assert registry.get(cid)["authority"]["status"] == "revoked"
    events = [r["event_type"] for r in registry.ledger.iter_records()
              if r["capability_id"] == cid]
    assert "reactivate" not in events


def test_permanent_revoke_refuses_readmission(authorized_capability):
    # Identical content digests to the same capability_id; the idempotent
    # admit path must refuse rather than silently return the revoked id.
    registry, cid, manifest, ev = authorized_capability
    registry.update_authority(_promotion(cid, "revoke", "authorized", "revoked",
                                         [], revocation_class="permanent"))
    with pytest.raises(ValueError, match="permanent revocation"):
        registry.admit(manifest, GOLDEN_GRAPH, [ev])
    assert registry.get(cid)["authority"]["status"] == "revoked"


def test_permanent_class_survives_registry_restart(authorized_capability,
                                                   tmp_path):
    # revocation_class is ledger-derived (D-010): a fresh registry over the
    # same root must reach the same verdict and enforce the same refusal.
    from verge.registry import CapabilityRegistry

    registry, cid, _, ev = authorized_capability
    registry.update_authority(_promotion(cid, "revoke", "authorized", "revoked",
                                         [], revocation_class="permanent"))
    reopened = CapabilityRegistry(tmp_path)
    assert reopened.revocation_class(cid) == "permanent"
    with pytest.raises(ValueError, match=r"permanent revocation.*cannot reactivate"):
        reopened.update_authority(_promotion(cid, "reactivate", "revoked",
                                             "candidate", [ev["evidence_id"]]))


# -- ledger round-trip ---------------------------------------------------------


def test_ledger_record_round_trips_revocation_class(authorized_capability):
    registry, cid, _, _ = authorized_capability
    stored = registry.update_authority(
        _promotion(cid, "revoke", "authorized", "revoked", [],
                   revocation_class="permanent"))
    assert stored["revocation_class"] == "permanent"
    # Replayed from disk, not just from the return value.
    revokes = [r for r in registry.ledger.iter_records()
               if r["capability_id"] == cid and r["event_type"] == "revoke"]
    assert revokes[-1]["revocation_class"] == "permanent"
    assert registry.ledger.verify() == (True, None)


# -- contract (CDD) ------------------------------------------------------------


def test_contract_accepts_revoke_with_revocation_class():
    from verge.contracts import validate

    record = _promotion("a" * 64, "revoke", "authorized", "revoked", [],
                        revocation_class="permanent")
    validate(record, "verge.promotion-record")


def test_contract_rejects_unknown_revocation_class():
    from verge.contracts import ContractViolation, validate

    record = _promotion("a" * 64, "revoke", "authorized", "revoked", [],
                        revocation_class="punitive")
    with pytest.raises(ContractViolation):
        validate(record, "verge.promotion-record")


def test_golden_valid_promotion_example_still_validates():
    from verge.contracts import validate

    instance = json.loads(
        (REPO / "contracts" / "examples" / "promotion-record.valid.json")
        .read_text()
    )
    validate(instance, "verge.promotion-record")


def test_golden_invalid_promotion_example_still_rejected():
    from verge.contracts import ContractViolation, validate

    instance = json.loads(
        (REPO / "contracts" / "examples" / "promotion-record.invalid.json")
        .read_text()
    )
    with pytest.raises(ContractViolation):
        validate(instance, "verge.promotion-record")
