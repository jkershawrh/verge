"""Integration — ARE-anchored promotion ledger (R-07 closure).

Requires the local are-immutable-ledger deployment (demo compose or the
manual podman stack: postgres + ledger, gRPC on localhost:19292).
Skips when the service is not reachable — the JSONL chain remains the
hermetic default; this test proves the ANCHORED mode when available.
"""

import json
import socket
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.cbt

NOW = "2026-10-21T00:00:00Z"
GOLDEN_GRAPH = json.loads(
    (Path(__file__).resolve().parents[2]
     / "contracts" / "examples" / "graph.valid.json").read_text()
)
# ARE is PERSISTENT anchored state shared across runs: every run must use
# unique record/capability identities (idempotency + ledger replay are
# correct behaviors the fixed-id tests would trip over).
RUN_SALT = uuid.uuid4().hex


def _are_up() -> bool:
    try:
        with socket.create_connection(("localhost", 19292), timeout=2):
            return True
    except OSError:
        return False


@pytest.mark.skipif(not _are_up(), reason="are-immutable-ledger not running")
def test_are_ledger_round_trip_and_chain_verify():
    from verge.hashing import digest_json
    from verge.ledger.are import AreLedger

    ledger = AreLedger(entry_type="verge.promotion.test")
    base = len(ledger)
    record = {
        "record_id": digest_json({"probe": "are-round-trip", "run": RUN_SALT}),
        "capability_id": "0" * 64,
        "event_type": "qualify", "from_status": "candidate",
        "to_status": "qualified",
        "evidence": {"evidence_ids": [], "policy_id": "p@1",
                     "satisfied_gates": []},
        "reason": "ARE integration probe",
        "authority": {"principal": "p@1", "method": "policy-automatic"},
        "recorded_at": NOW,
    }
    stored = ledger.append(record)
    assert stored["are"]["entry_id"]
    records = list(ledger.iter_records())
    assert any(r["record_id"] == record["record_id"] for r in records)
    ok, bad = ledger.verify()
    assert ok, f"ARE chain verify failed at {bad}"
    assert len(ledger) >= base + 1


@pytest.mark.skipif(not _are_up(), reason="are-immutable-ledger not running")
def test_are_backed_registry_full_lifecycle(tmp_path):
    """The R-07 closure: the promotion lifecycle runs on the REAL
    Postgres-backed, role-verified ledger; authority is ARE-anchored."""
    from verge.hashing import digest_json
    from verge.ledger.are import AreLedger
    from verge.registry import CapabilityRegistry

    ledger = AreLedger(entry_type="verge.promotion.test")
    registry = CapabilityRegistry(tmp_path, ledger=ledger)

    ev_body = {
        "capability_id": None, "graph_ref": digest_json(GOLDEN_GRAPH),
        "kind": "property", "verdict": "pass",
        "cases": {"count": 30, "seed": 0, "generator": "t"},
        "outcome": {"passed": 30, "failed": 0, "errors": 0},
        "verifier": {"identity": f"t-{RUN_SALT[:8]}", "kind": "unit-test",
                     "independence_claim": "t"},
        "claim_scope": "t", "artifacts": [], "created_at": NOW,
    }
    ev = {"evidence_id": digest_json(ev_body), **ev_body}
    m_body = {
        "version": 1, "name": f"are-probe-{RUN_SALT[:8]}",
        "task_signature": {"task_type": "data.list.sort_words",
                           "input_schema_digest": digest_json({"type": "object"}),
                           "output_schema_digest": digest_json({"type": "object"})},
        "input_schema": {"type": "object"}, "output_schema": {"type": "object"},
        "semantics": {"description": "t", "preconditions": [],
                      "postconditions": []},
        "dependencies": [],
        "permissions": {"side_effects": "none", "network": False,
                        "filesystem": False},
        "implementation": {"kind": "graph",
                           "graph_ref": digest_json(GOLDEN_GRAPH),
                           "opset_version": "1.0.0",
                           "implementation_digest": digest_json(GOLDEN_GRAPH)},
        "verification": [], "performance_profile": None,
        "authority": {"status": "candidate", "promotion_events": []},
        "provenance": {"created_by": "t", "created_at": NOW,
                       "trace_ref": None, "experiment_id": None},
    }
    manifest = {"capability_id": digest_json(m_body), **m_body}
    cid = registry.admit(manifest, GOLDEN_GRAPH, [ev])
    def promotion(event_type, from_s, to_s):
        body = {
            "capability_id": cid, "event_type": event_type,
            "from_status": from_s, "to_status": to_s,
            "evidence": {"evidence_ids": [ev["evidence_id"]],
                         "policy_id": "p@1", "satisfied_gates": []},
            "reason": "are probe", "authority": {"principal": "p@1",
                                                  "method": "policy-automatic"},
            "recorded_at": NOW,
        }
        return {"record_id": digest_json(body), **body}

    registry.update_authority(promotion("qualify", "candidate", "qualified"))
    registry.update_authority(promotion("authorize", "qualified", "authorized"))
    assert registry.authorized(cid) is True  # ARE-anchored replay

    registry.update_authority(promotion("revoke", "authorized", "revoked"))
    assert registry.authorized(cid) is False
    assert registry.revocation_class(cid) == "advisory"

    ok, bad = ledger.verify()
    assert ok, f"ARE chain verify failed at {bad}"
