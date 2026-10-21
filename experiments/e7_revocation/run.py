"""E7: drift, failure, and revocation — enforcement experiment.

Registry-level execution (no LLM, no engine): exercises the REAL
CapabilityRegistry + hash-chain ledger + projection verification against the
frozen scenarios in scenarios.json. Engine-level fallback behavior (a revoked
task falling back to the generative lane) is covered by the BDD suite; this
experiment proves the L7/L9 enforcement invariants.

Run: uv run python -m experiments.e7_revocation.run
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from verge.engine.projection import ledger_authoritative_status, projection_is_sound
from verge.hashing import digest_json
from verge.registry import CapabilityRegistry

HERE = Path(__file__).resolve().parent
SCENARIOS_JSON = HERE.parent / "e7-revocation" / "scenarios.json"
NOW = "2026-10-21T00:00:00Z"
GOLDEN_GRAPH = json.loads(
    (HERE.parent.parent / "contracts" / "examples" / "graph.valid.json").read_text()
)


def _evidence(verdict="pass", kind="property"):
    body = {
        "capability_id": None,
        "graph_ref": digest_json(GOLDEN_GRAPH),
        "kind": kind,
        "verdict": verdict,
        "cases": {"count": 30, "seed": 0, "generator": "e7"},
        "outcome": {"passed": 30 if verdict == "pass" else 28,
                    "failed": 0 if verdict == "pass" else 2, "errors": 0},
        "verifier": {"identity": "e7-runner", "kind": "unit-test",
                     "independence_claim": "same process as registry code"},
        "claim_scope": "e7 enforcement check; not behavioral verification",
        "artifacts": [],
        "created_at": NOW,
    }
    return {"evidence_id": digest_json(body), **body}


def _manifest(task_type):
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
        "semantics": {"description": "e7 fixture", "preconditions": [],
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
        "provenance": {"created_by": "e7-runner", "created_at": NOW,
                       "trace_ref": None, "experiment_id": "e7-revocation"},
    }
    return {"capability_id": digest_json(body), **body}


def _promotion(cid, event_type, from_s, to_s, evidence_ids):
    body = {
        "capability_id": cid,
        "event_type": event_type,
        "from_status": from_s,
        "to_status": to_s,
        "evidence": {"evidence_ids": evidence_ids,
                     "policy_id": "policy:default@1",
                     "satisfied_gates": ["static", "property>=30-cases"]},
        "reason": f"e7 scenario step: {event_type}",
        "authority": {"principal": "policy:default@1",
                      "method": "policy-automatic"},
        "recorded_at": NOW,
    }
    return {"record_id": digest_json(body), **body}


def _authorize_through(registry, cid, evidence_ids):
    registry.update_authority(_promotion(cid, "qualify", "candidate", "qualified",
                                         evidence_ids))
    registry.update_authority(_promotion(cid, "authorize", "qualified",
                                         "authorized", evidence_ids))


def scenario_revoke_then_execute(checks):
    with tempfile.TemporaryDirectory() as tmp:
        registry = CapabilityRegistry(Path(tmp))
        ev = _evidence()
        cid = registry.admit(_manifest("data.list.reverse_words"), GOLDEN_GRAPH, [ev])
        _authorize_through(registry, cid, [ev["evidence_id"]])
        registry.update_authority(_promotion(cid, "revoke", "authorized", "revoked", []))
        checks.append(("revoked_not_authorized", registry.authorized(cid) is False))
        ledger_events = [r["event_type"] for r in registry.ledger.iter_records()
                         if r["capability_id"] == cid]
        checks.append(("ledger_has_revocation", "revoke" in ledger_events))
        refused = False
        try:
            registry.update_authority(
                _promotion(cid, "authorize", "revoked", "authorized", []))
        except ValueError:
            refused = True
        checks.append(("reauthorize_refused", refused))
        checks.append(("ledger_authoritative_revoked",
                       ledger_authoritative_status(registry, cid) == "revoked"))


def scenario_expire_then_execute(checks):
    with tempfile.TemporaryDirectory() as tmp:
        registry = CapabilityRegistry(Path(tmp))
        ev = _evidence()
        cid = registry.admit(_manifest("data.string.upper_join"), GOLDEN_GRAPH, [ev])
        _authorize_through(registry, cid, [ev["evidence_id"]])
        registry.update_authority(_promotion(cid, "expire", "authorized", "expired", []))
        checks.append(("expired_not_authorized", registry.authorized(cid) is False))
        checks.append(("ledger_authoritative_expired",
                       ledger_authoritative_status(registry, cid) == "expired"))


def scenario_tampered_manifest(checks):
    with tempfile.TemporaryDirectory() as tmp:
        registry = CapabilityRegistry(Path(tmp))
        ev = _evidence()
        cid = registry.admit(_manifest("data.string.normalize_email_list"),
                             GOLDEN_GRAPH, [ev])
        _authorize_through(registry, cid, [ev["evidence_id"]])
        registry.update_authority(_promotion(cid, "revoke", "authorized", "revoked", []))
        # Tamper: resurrect the capability in the projection.
        path = registry.root / "capabilities" / f"{cid}.json"
        manifest = json.loads(path.read_text())
        manifest["authority"]["status"] = "authorized"
        path.write_text(json.dumps(manifest))
        checks.append(("tamper_detected_via_ledger",
                       projection_is_sound(registry, cid) is False))
        checks.append(("ledger_status_still_revoked",
                       ledger_authoritative_status(registry, cid) == "revoked"))


def scenario_schema_drift(checks):
    with tempfile.TemporaryDirectory() as tmp:
        registry = CapabilityRegistry(Path(tmp))
        ev = _evidence()
        cid = registry.admit(_manifest("data.list.sort_words"), GOLDEN_GRAPH, [ev])
        _authorize_through(registry, cid, [ev["evidence_id"]])
        drifted_schema = {
            "type": "object", "required": ["words", "extra"],
            "properties": {"words": {"type": "array", "items": {"type": "string"}},
                           "extra": {"type": "string"}},
        }
        matches = registry.find_by_signature("data.list.sort_words",
                                             drifted_schema, {"type": "object"})
        checks.append(("drifted_signature_misses", [m for m in matches
                        if registry.authorized(m["capability_id"])] == []))


def scenario_failed_verification_no_promotion(checks):
    with tempfile.TemporaryDirectory() as tmp:
        registry = CapabilityRegistry(Path(tmp))
        failing = _evidence(verdict="fail")
        cid = registry.admit(_manifest("data.number.abs_sum"), GOLDEN_GRAPH,
                             [failing])
        refused = False
        message = ""
        try:
            _authorize_through(registry, cid, [failing["evidence_id"]])
        except ValueError as exc:
            refused = True
            message = str(exc)
        checks.append(("authorize_without_pass_refused", refused))
        checks.append(("refusal_names_evidence", "evidence" in message.lower()))
        checks.append(("capability_not_authorized", registry.authorized(cid) is False))


def scenario_illegal_transition(checks):
    with tempfile.TemporaryDirectory() as tmp:
        registry = CapabilityRegistry(Path(tmp))
        ev = _evidence()
        cid = registry.admit(_manifest("data.string.upper_join"), GOLDEN_GRAPH, [ev])
        refused = False
        try:
            registry.update_authority(
                _promotion(cid, "authorize", "candidate", "authorized",
                           [ev["evidence_id"]]))
        except ValueError:
            refused = True
        checks.append(("candidate_direct_to_authorized_refused", refused))


SCENARIOS = {
    "revoke-then-execute": scenario_revoke_then_execute,
    "expire-then-execute": scenario_expire_then_execute,
    "tampered-manifest": scenario_tampered_manifest,
    "schema-drift": scenario_schema_drift,
    "failed-verification-no-promotion": scenario_failed_verification_no_promotion,
    "illegal-transition": scenario_illegal_transition,
}


def main() -> int:
    scenarios = json.loads(SCENARIOS_JSON.read_text())["scenarios"]
    results = []
    for scenario in scenarios:
        sid = scenario["scenario_id"]
        checks: list[tuple[str, bool]] = []
        SCENARIOS[sid](checks)
        passed = all(ok for _, ok in checks)
        results.append({
            "scenario_id": sid,
            "status": "pass" if passed else "fail",
            "checks": [{"name": n, "ok": ok} for n, ok in checks],
        })
        print(f"  {sid}: {'PASS' if passed else 'FAIL'} "
              f"({sum(1 for _, ok in checks if ok)}/{len(checks)} checks)")

    n_pass = sum(1 for r in results if r["status"] == "pass")
    manifest = {
        "experiment_id": "e7-revocation",
        "ran_at": NOW,
        "environment": {
            "python": sys.version.split()[0],
            "verge": __import__("verge").__version__,
            "commit": subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                capture_output=True, text=True, cwd=HERE).stdout.strip(),
        },
        "scope": (
            "Registry-level enforcement (real CapabilityRegistry + hash-chain "
            "ledger + projection verification). No LLM backends involved. "
            "Engine-level fallback behavior is covered by the BDD suite."
        ),
        "scenarios": results,
        "summary": {"n_scenarios": len(results), "n_pass": n_pass,
                    "n_fail": len(results) - n_pass},
    }
    out_dir = HERE / "results" / "run-1"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "result.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"E7 complete: {n_pass}/{len(results)} scenarios passed. "
          f"Result: {out_dir / 'result.json'}")
    return 0 if n_pass == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
