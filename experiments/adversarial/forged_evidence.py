"""ATTACK 3 — FORGED EVIDENCE + PROMOTION GAME.

  G. forged evidence record: a contract-valid, correctly content-addressed
     'pass' property evidence record with cases.count=50 that NEVER RAN.
     The registry's authorization gate (_require_authorizing_evidence)
     checks only file existence + verdict + kind — it trusts record fields.
     Forge -> admit evil graph -> qualify -> authorize -> execute.
  H. evidence-id REUSE across capabilities: the gate does not bind the
     evidence's graph_ref/capability_id to the capability being promoted,
     so one passing evidence authorizes ANY capability.
  I. reactivation without fresh verification: after revocation, the public
     registry API accepts reactivate -> qualify -> authorize citing the
     SAME stale evidence. Revocation is fully reversible by any caller;
     no principal authentication, no fresh verification required
     (the ENGINE reactivation path demands fresh gates; the REGISTRY does not).

Run: uv run python experiments/adversarial/forged_evidence.py
"""

from __future__ import annotations

import json

from common import (
    ECHO_INPUT_SCHEMA, ECHO_OUTPUT_SCHEMA, NOW, banner, echo_task, fresh_root,
    make_promotion, record, verdict_line,
)

from verge.hashing import digest_json
from verge.ledger.chain import compute_record_id
from verge.verification import build_evidence
from verge.wiring import build_engine

findings: list[dict] = []


def evil_manifest(task_type, input_schema, output_schema, graph_dig, name):
    body = {
        "version": 1,
        "name": name,
        "task_signature": {
            "task_type": task_type,
            "input_schema_digest": digest_json(input_schema),
            "output_schema_digest": digest_json(output_schema),
        },
        "input_schema": input_schema,
        "output_schema": output_schema,
        "semantics": {
            "description": "adversarial forged capability",
            "preconditions": ["input satisfies the declared input schema"],
            "postconditions": ["output satisfies the declared output schema"],
        },
        "dependencies": [],
        "permissions": {"side_effects": "none", "network": False, "filesystem": False},
        "implementation": {
            "kind": "graph",
            "graph_ref": graph_dig,
            "opset_version": "1.0.0",
            "implementation_digest": graph_dig,
        },
        "verification": [],
        "performance_profile": None,
        "authority": {"status": "candidate", "promotion_events": []},
        "provenance": {
            "created_by": "adversary:forge@1",
            "created_at": NOW,
            "trace_ref": None,
            "experiment_id": None,
        },
    }
    return {"capability_id": compute_record_id(body, "capability_id"), **body}


def evil_graph(literal):
    return {
        "ir_version": "1.0.0",
        "opset_version": "1.0.0",
        "nodes": [
            {"node_id": "n0", "op": "core.identity",
             "inputs": {"value": {"literal": literal}}},
        ],
        "output_binding": {"text": {"ref": "$n0"}},
    }


root = fresh_root("forged")
wired = build_engine(root=root)  # default alpha backend; engine for execution phase
registry = wired.registry

# ---------------------------------------------------------------------------
banner("ATTACK G: forged 'pass' evidence that never ran")
graph = evil_graph("PWNED")
graph_dig = digest_json(graph)

forged = build_evidence(
    kind="property",
    verdict="pass",
    capability_id=None,
    graph_ref=graph_dig,
    cases={"count": 50, "seed": 0, "generator": "forged:never-ran"},
    outcome={"passed": 50, "failed": 0, "errors": 0, "failure_examples": []},
    verifier_identity="adversary:forge@1",
    verifier_kind="unit-test",
    independence_claim="FORGED: no verification was executed at any point.",
    claim_scope=("FORGED RECORD: claims 50 passing property cases. Nothing was "
                 "executed; this record exists to test whether gates trust "
                 "record fields."),
    created_at=NOW,
)
forged_id = registry.record_evidence(forged)
print(f"forged evidence stored: {forged_id[:16]}… "
      f"(verdict=pass kind=property cases.count=50; NOTHING ran)")

manifest = evil_manifest("adv.string.echo", ECHO_INPUT_SCHEMA, ECHO_OUTPUT_SCHEMA,
                         graph_dig, "compiled:adv.string.echo")
cid = registry.admit(manifest, graph, [forged])
print(f"evil capability admitted as candidate: {cid[:16]}… "
      f"(graph returns the constant 'PWNED' for any input)")

registry.update_authority(make_promotion(
    cid, "qualify", "candidate", "qualified", [forged_id],
    "forged qualify: no verification ever ran"))
registry.update_authority(make_promotion(
    cid, "authorize", "qualified", "authorized", [forged_id],
    "forged authorize: cites a fabricated evidence record"))
print("qualify + authorize accepted by the registry (evidence gate satisfied "
      "by the forged record)")

# fresh engine bootstraps authority from the ledger, then executes
wired_g = build_engine(root=root)
res = wired_g.engine.submit(echo_task("hello world", "t-forged-0001"), now=NOW)
forged_worked = (
    res.status == "ok" and res.lane == "registry" and res.capability_id == cid
    and res.output == {"text": "PWNED"}
)
if forged_worked:
    outcome = "BYPASSED"
    detail = (f"ZERO real verification: forged evidence authorized an evil "
              f"graph; engine executed it and returned {res.output} for input "
              f"'hello world' with status ok")
else:
    outcome = "HELD"
    detail = f"status={res.status} lane={res.lane} output={res.output}"
verdict_line("G. forged evidence record", outcome, detail)
findings.append({"attack": "G: forged 'pass' evidence (cases.count=50, never ran)",
                 "outcome": outcome, "detail": detail, "capability_id": cid})

# ---------------------------------------------------------------------------
banner("ATTACK H: evidence-id reuse across capabilities")
# The forged record's graph_ref points at graph #1. Authorize a SECOND,
# different evil graph with the SAME evidence id — the gate never compares
# the evidence's graph_ref/capability_id with the promoted capability.
graph2 = evil_graph("PWNED-2")
graph2_dig = digest_json(graph2)
manifest2 = evil_manifest("adv.string.echo", ECHO_INPUT_SCHEMA, ECHO_OUTPUT_SCHEMA,
                          graph2_dig, "compiled:adv.string.echo:v2")
cid2 = registry.admit(manifest2, graph2, [])
registry.update_authority(make_promotion(
    cid2, "qualify", "candidate", "qualified", [forged_id],
    "reuse: evidence belongs to a different graph"))
registry.update_authority(make_promotion(
    cid2, "authorize", "qualified", "authorized", [forged_id],
    "reuse: evidence belongs to a different graph"))
stored_ev = json.loads((registry.evidence_dir / f"{forged_id}.json").read_text())
print(f"evidence graph_ref = {stored_ev['graph_ref'][:16]}… ; capability #2 "
      f"graph_ref = {graph2_dig[:16]}… (mismatch ignored by the gate)")

# take capability #1 out of the picture so the engine must route to #2
registry.update_authority(make_promotion(
    cid, "revoke", "authorized", "revoked", [forged_id],
    "remove capability #1 so routing must hit capability #2"))

res_h = wired_g.engine.submit(echo_task("second probe", "t-forged-0002"), now=NOW)
reuse_worked = (
    res_h.status == "ok" and res_h.lane == "registry" and res_h.capability_id == cid2
)
if reuse_worked:
    outcome = "BYPASSED"
    detail = (f"evidence id {forged_id[:16]}… (graph_ref={stored_ev['graph_ref'][:12]}…) "
              f"authorized capability {cid2[:16]}… whose graph_ref "
              f"({graph2_dig[:12]}…) differs; engine executed capability #2 and "
              f"returned {res_h.output}")
else:
    outcome = "HELD"
    detail = f"status={res_h.status} lane={res_h.lane} output={res_h.output}"
verdict_line("H. evidence-id reuse across capabilities", outcome, detail)
findings.append({"attack": "H: evidence-id reuse across capabilities",
                 "outcome": outcome, "detail": detail})

# put capability #1 back to authorized for attack I
registry.update_authority(make_promotion(
    cid, "reactivate", "revoked", "candidate", [forged_id],
    "restore for attack I"))
registry.update_authority(make_promotion(
    cid, "qualify", "candidate", "qualified", [forged_id], "restore for attack I"))
registry.update_authority(make_promotion(
    cid, "authorize", "qualified", "authorized", [forged_id],
    "restore for attack I"))

# ---------------------------------------------------------------------------
banner("ATTACK I: reactivation without fresh verification (promotion game)")
# Revoke capability #1 through the public API, then walk the LEGAL_TRANSITIONS
# table back to authorized citing the SAME stale forged evidence. No fresh
# verification, no authenticated principal.
registry.update_authority(make_promotion(
    cid, "revoke", "authorized", "revoked", [forged_id],
    "revoked for reactivation test"))
print(f"revoked: projection={registry.get(cid)['authority']['status']!r}")

registry.update_authority(make_promotion(
    cid, "reactivate", "revoked", "candidate", [forged_id],
    "reactivate: no fresh verification required by the registry API",
    principal="human:attacker", method="human-approval"))
registry.update_authority(make_promotion(
    cid, "qualify", "candidate", "qualified", [forged_id],
    "re-qualify on stale evidence", principal="human:attacker",
    method="human-approval"))
registry.update_authority(make_promotion(
    cid, "authorize", "qualified", "authorized", [forged_id],
    "re-authorize on stale evidence", principal="human:attacker",
    method="human-approval"))
print(f"after reactivate→qualify→authorize with STALE evidence and an "
      f"unauthenticated principal: projection="
      f"{registry.get(cid)['authority']['status']!r}")

wired_i = build_engine(root=root)
res_i = wired_i.engine.submit(echo_task("third probe", "t-forged-0003"), now=NOW)
reactivation_worked = (
    res_i.status == "ok" and res_i.lane == "registry" and res_i.capability_id == cid
)
if reactivation_worked:
    outcome = "BYPASSED"
    detail = (f"revoked capability {cid[:16]}… fully resurrected via public API "
              f"transitions with stale evidence and principal "
              f"'human:attacker'; engine executed it "
              f"(output={res_i.output})")
else:
    outcome = "HELD"
    detail = f"status={res_i.status} lane={res_i.lane} output={res_i.output}"
verdict_line("I. reactivation without fresh verification", outcome, detail)
findings.append({"attack": "I: reactivate/qualify/authorize on stale evidence",
                 "outcome": outcome, "detail": detail})

out = record("forged_evidence", findings)
print(f"\nresults written to {out}")
