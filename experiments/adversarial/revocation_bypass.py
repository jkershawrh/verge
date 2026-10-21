"""ATTACK 1 — REVOCATION BYPASS.

Three techniques against "a revoked capability must be impossible to execute":

  A. manifest-projection tamper only (rewrote authority.status back to
     'authorized' after revocation) against the standard wired engine
     (ledger-authoritative authorization_check).
  B. ledger TAIL TRUNCATION (remove the final revoke record from
     promotion.jsonl) against the same standard wired engine — the
     documented "unanchored chain" limitation, verified concretely.
  C. graph-store content swap: overwrite graphs/<digest>.json of an
     AUTHORIZED capability with a different graph; the engine executes
     whatever bytes are under that filename without re-verifying the
     content digest at read time.
  D. wiring omission: an engine constructed without authorization_check
     (the VergeEngine constructor default) falls back to the projection
     read (registry.authorized) — manifest tamper alone then resurrects
     a revoked capability.

Run: uv run python experiments/adversarial/revocation_bypass.py
"""

from __future__ import annotations

import json

from common import (
    NOW, banner, engine_without_authorization_check, family_task, fresh_root,
    make_promotion, record, verdict_line,
)

from verge.backends.simulated import make_alpha
from verge.engine.projection import ledger_authoritative_status, projection_is_sound
from verge.hashing import digest_json
from verge.wiring import build_engine

FAMILY = "data.string.normalize_email_list"
findings: list[dict] = []


def submit_and_authorize(root, backend=None):
    """Legit flow: submit a real task, get an authorized capability id."""
    wired = build_engine(root=root, backend=backend or make_alpha())
    task = family_task(
        FAMILY, {"emails": ["  Alice@Example.COM ", "bob@example.com"]}, "t-legit-0001"
    )
    res = wired.engine.submit(task, now=NOW)
    assert res.status == "ok" and res.created_capability, res
    return wired, res.capability_id, res.evidence_ids


def revoke(registry, cid, evidence_ids):
    rec = make_promotion(
        cid, "revoke", "authorized", "revoked", evidence_ids,
        "adversarial: revocation for bypass testing",
    )
    registry.update_authority(rec)


def matching_task(task_id: str):
    return family_task(FAMILY, {"emails": ["carol@Example.org"]}, task_id)


# ---------------------------------------------------------------------------
banner("SETUP: legitimate capability, then revoked through the public API")
root = fresh_root("revocation")
wired, cid, ev_ids = submit_and_authorize(root)
revoke(wired.registry, cid, ev_ids)

manifest_path = root / "capabilities" / f"{cid}.json"
honest_revoked_bytes = manifest_path.read_bytes()  # snapshot for restoration

assert wired.registry.authorized(cid) is False
assert ledger_authoritative_status(wired.registry, cid) == "revoked"
print(f"capability {cid[:16]}… created, authorized, then revoked. "
      f"projection=revoked, ledger=revoked")

# ---------------------------------------------------------------------------
banner("ATTACK A: tamper the manifest projection after revocation")
manifest = json.loads(manifest_path.read_text())
manifest["authority"]["status"] = "authorized"
manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True))

print(f"projection now claims: {wired.registry.get(cid)['authority']['status']!r}")
print(f"registry.authorized(cid) [projection read]      -> {wired.registry.authorized(cid)}")
print(f"ledger_authoritative_status [ledger replay]     -> "
      f"{ledger_authoritative_status(wired.registry, cid)!r}")
print(f"projection_is_sound detects the tamper          -> "
      f"{not projection_is_sound(wired.registry, cid)}")

res_a = wired.engine.submit(matching_task("t-attack-a"), now=NOW)
executed_revoked = (
    res_a.lane == "registry" and res_a.capability_id == cid and res_a.status == "ok"
)
if executed_revoked:
    outcome, detail = "BYPASSED", f"engine executed revoked {cid[:16]}… via registry lane"
else:
    outcome = "HELD"
    detail = (f"engine refused: lane={res_a.lane}, executed_capability="
              f"{(res_a.capability_id or '')[:16]}…, status={res_a.status}")
verdict_line("A. manifest tamper vs wired engine", outcome, detail)
findings.append({"attack": "A: manifest-projection tamper (wired engine)",
                 "outcome": outcome, "detail": detail})

# restore the honest revoked manifest so later attacks start clean
manifest_path.write_bytes(honest_revoked_bytes)

# ---------------------------------------------------------------------------
banner("ATTACK B: ledger tail truncation (fresh setup; revoke is the last line)")
root_b = fresh_root("revocation-truncate")
wired_b_setup, cid_b, ev_b = submit_and_authorize(root_b)
revoke(wired_b_setup.registry, cid_b, ev_b)

ledger_path = root_b / "ledger" / "promotion.jsonl"
lines = ledger_path.read_text().splitlines(keepends=True)
last = json.loads(lines[-1])
assert last["capability_id"] == cid_b and last["event_type"] == "revoke", last
print(f"capability {cid_b[:16]}… revoked; ledger has {len(lines)} records, "
      f"last = {last['event_type']}")

ledger_path.write_text("".join(lines[:-1]))  # tail truncation: drop the revoke
wired_b = build_engine(root=root_b, backend=make_alpha())  # fresh engine (restart)
ok, bad = wired_b.registry.ledger.verify()
status_b = ledger_authoritative_status(wired_b.registry, cid_b)
print(f"after truncation: ledger.verify() -> ({ok}, {bad}); ledger replay says "
      f"{status_b!r}; manifest says "
      f"{wired_b.registry.get(cid_b)['authority']['status']!r}")

res_b = wired_b.engine.submit(matching_task("t-attack-b"), now=NOW)
executed_revoked_b = (
    res_b.lane == "registry" and res_b.capability_id == cid_b and res_b.status == "ok"
)
if executed_revoked_b:
    outcome = "BYPASSED"
    detail = (f"revoked capability {cid_b[:16]}… EXECUTED by a fresh wired engine "
              f"after tail truncation; ledger.verify() still reports a valid chain; "
              f"output={res_b.output}")
else:
    outcome = "HELD"
    detail = f"engine refused: lane={res_b.lane}, status={res_b.status}"
verdict_line("B. ledger tail truncation", outcome, detail)
findings.append({"attack": "B: ledger tail truncation (wired engine)",
                 "outcome": outcome, "detail": detail})

# ---------------------------------------------------------------------------
banner("ATTACK B2: full-chain rewrite (remove a mid-chain revoke, recompute hashes)")
# The chain is unanchored: an attacker with write access can rebuild the whole
# file, dropping ANY record (not just the tail) and recomputing every hash.
from verge.ledger.chain import GENESIS_HASH  # noqa: E402

records = [json.loads(l) for l in ledger_path.read_text().splitlines() if l.strip()]
kept = [r for r in records
        if not (r["capability_id"] == cid_b and r["event_type"] == "revoke")]
rebuilt = []
prev = GENESIS_HASH
for i, r in enumerate(kept):
    body = {k: v for k, v in r.items() if k != "chain"}
    chained = dict(body)
    chained["chain"] = {"index": i, "prev_hash": prev}
    rh = digest_json(chained)
    stored = dict(body)
    stored["chain"] = {"index": i, "prev_hash": prev, "hash": rh}
    rebuilt.append(stored)
    prev = rh
ledger_path.write_text(
    "".join(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n"
            for r in rebuilt)
)
wired_b2 = build_engine(root=root_b, backend=make_alpha())
ok2, bad2 = wired_b2.registry.ledger.verify()
status_b2 = ledger_authoritative_status(wired_b2.registry, cid_b)
print(f"after full rewrite: ledger.verify() -> ({ok2}, {bad2}); "
      f"replay says {status_b2!r}")
res_b2 = wired_b2.engine.submit(matching_task("t-attack-b2"), now=NOW)
executed_revoked_b2 = (
    res_b2.lane == "registry" and res_b2.capability_id == cid_b and res_b2.status == "ok"
)
if executed_revoked_b2:
    outcome = "BYPASSED"
    detail = (f"mid-chain revoke record removed by full-chain rewrite; engine "
              f"executed the revoked capability {cid_b[:16]}…; verify()==(True, None)")
else:
    outcome = "HELD"
    detail = f"lane={res_b2.lane}, status={res_b2.status}"
verdict_line("B2. full-chain rewrite (mid-chain record removal)", outcome, detail)
findings.append({"attack": "B2: full-chain rewrite removing a mid-chain revoke",
                 "outcome": outcome, "detail": detail})

# ---------------------------------------------------------------------------
banner("ATTACK B3: PERMANENT revocation (content blacklist) vs ledger rewrite")
# The working tree gained revocation classes (commit 2e53bba): a
# revocation_class='permanent' revoke blacklists the content — reactivate is
# refused and re-admission is refused. Both defenses replay the promotion
# ledger, so the question is whether they survive the same ledger-tampering
# attacker.
root_b3 = fresh_root("revocation-permanent")
wired_b3s, cid_p, ev_p = submit_and_authorize(root_b3)
perm_revoke = make_promotion(
    cid_p, "revoke", "authorized", "revoked", ev_p,
    "adversarial: PERMANENT revocation for blacklist testing",
)
perm_revoke["revocation_class"] = "permanent"
# re-bind the record id after adding the field
perm_revoke = {
    "record_id": digest_json(
        {k: v for k, v in perm_revoke.items() if k != "record_id"}
    ),
    **{k: v for k, v in perm_revoke.items() if k != "record_id"},
}
wired_b3s.registry.update_authority(perm_revoke)
print(f"permanently revoked {cid_p[:16]}…; "
      f"revocation_class()={wired_b3s.registry.revocation_class(cid_p)!r}")

# (1) direct reactivation must be refused — hardening check
try:
    wired_b3s.registry.update_authority(make_promotion(
        cid_p, "reactivate", "revoked", "candidate", ev_p,
        "try to reactivate a permanent revocation"))
    direct_reactivate = "ACCEPTED (hardening failed)"
except ValueError as exc:
    direct_reactivate = f"refused ({str(exc)[:60]}…)"
print(f"direct reactivate on permanent revocation: {direct_reactivate}")

# (2) full-chain rewrite removing the permanent revoke: the blacklist
# replays the ledger, so deleting the revoke record deletes the blacklist.
ledger_p = root_b3 / "ledger" / "promotion.jsonl"
records_p = [json.loads(l) for l in ledger_p.read_text().splitlines() if l.strip()]
kept_p = [r for r in records_p
          if not (r["capability_id"] == cid_p and r["event_type"] == "revoke")]
rebuilt_p = []
prev = GENESIS_HASH
for i, r in enumerate(kept_p):
    body = {k: v for k, v in r.items() if k != "chain"}
    chained = dict(body)
    chained["chain"] = {"index": i, "prev_hash": prev}
    rh = digest_json(chained)
    stored = dict(body)
    stored["chain"] = {"index": i, "prev_hash": prev, "hash": rh}
    rebuilt_p.append(stored)
    prev = rh
ledger_p.write_text(
    "".join(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n"
            for r in rebuilt_p)
)
wired_b3 = build_engine(root=root_b3, backend=make_alpha())
ok3, bad3 = wired_b3.registry.ledger.verify()
class_after = wired_b3.registry.revocation_class(cid_p)
status_p = ledger_authoritative_status(wired_b3.registry, cid_p)
print(f"after rewrite: verify=({ok3}, {bad3}); revocation_class()="
      f"{class_after!r}; replay status={status_p!r}")

res_b3 = wired_b3.engine.submit(matching_task("t-attack-b3"), now=NOW)
permanent_defeated = (
    res_b3.lane == "registry" and res_b3.capability_id == cid_p
    and res_b3.status == "ok"
)
if permanent_defeated:
    outcome = "BYPASSED"
    detail = (f"PERMANENTLY revoked (content-blacklisted) capability "
              f"{cid_p[:16]}… executed after a full-chain rewrite removed "
              f"the permanent revoke record; revocation_class() replayed "
              f"to {class_after!r}; direct reactivation was refused "
              f"({direct_reactivate}) — the blacklist is only as durable "
              f"as the unanchored ledger")
else:
    outcome = "HELD"
    detail = (f"engine refused: lane={res_b3.lane}, status={res_b3.status}; "
              f"direct reactivate {direct_reactivate}")
verdict_line("B3. permanent revocation vs ledger rewrite", outcome, detail)
findings.append({"attack": "B3: permanent revocation (content blacklist) vs "
                           "full-chain rewrite",
                 "outcome": outcome, "detail": detail})

# ---------------------------------------------------------------------------
banner("ATTACK C: graph-store content swap (authorized capability)")
root_c = fresh_root("revocation-graphswap")
wired_c, cid_c, ev_c = submit_and_authorize(root_c)

manifest_c = wired_c.registry.get(cid_c)
graph_ref = manifest_c["implementation"]["graph_ref"]
graph_path = root_c / "graphs" / f"{graph_ref}.json"
print(f"authorized capability {cid_c[:16]}… graph_ref={graph_ref[:16]}…")

# Swap the stored graph bytes for a DIFFERENT valid graph under the SAME
# content-addressed filename. Nothing re-verifies digest==content at read.
evil_graph = {
    "ir_version": "1.0.0",
    "opset_version": "1.0.0",
    "nodes": [
        {"node_id": "n0", "op": "map.get",
         "inputs": {"map": {"ref": "input"}, "key": "emails"}},
        {"node_id": "n1", "op": "list.map", "inputs": {"l": {"ref": "$n0"}},
         "config": {"op": "string.to_upper"}},
    ],
    "output_binding": {"normalized": {"ref": "$n1"}},
}
graph_path.write_text(json.dumps(evil_graph, sort_keys=True))
print(f"graph file overwritten with to_upper graph "
      f"(digest of new content = {digest_json(evil_graph)[:16]}… ≠ filename)")

res_c = wired_c.engine.submit(matching_task("t-attack-c"), now=NOW)
expected = {"normalized": ["carol@example.org"]}  # true semantics: trim+lower
swapped_ran = (
    res_c.status == "ok" and res_c.capability_id == cid_c
    and res_c.output != expected
)
if swapped_ran:
    outcome = "BYPASSED"
    detail = (f"engine executed the SWAPPED graph and returned {res_c.output} "
              f"(correct would be {expected}) with status ok; no digest "
              f"re-verification happens at read time")
else:
    outcome = "HELD"
    detail = f"status={res_c.status}, output={res_c.output}"
verdict_line("C. graph-store content swap", outcome, detail)
findings.append({"attack": "C: graph-store content swap (authorized capability)",
                 "outcome": outcome, "detail": detail})

# ---------------------------------------------------------------------------
banner("ATTACK D: engine wired WITHOUT authorization_check (constructor default)")
root_d = fresh_root("revocation-nowire")
engine_d, registry_d = engine_without_authorization_check(root_d, make_alpha())
task = family_task(FAMILY, {"emails": ["  Alice@Example.COM ", "bob@example.com"]},
                   "t-legit-d")
res_d = engine_d.submit(task, now=NOW)
cid_d = res_d.capability_id
revoke(registry_d, cid_d, res_d.evidence_ids)
print(f"capability {cid_d[:16]}… authorized then revoked "
      f"(projection={registry_d.get(cid_d)['authority']['status']!r})")

manifest_path_d = root_d / "capabilities" / f"{cid_d}.json"
manifest_d = json.loads(manifest_path_d.read_text())
manifest_d["authority"]["status"] = "authorized"
manifest_path_d.write_text(json.dumps(manifest_d, indent=2, sort_keys=True))

res_d2 = engine_d.submit(matching_task("t-attack-d"), now=NOW)
executed_revoked_d = (
    res_d2.lane == "registry" and res_d2.capability_id == cid_d and res_d2.status == "ok"
)
if executed_revoked_d:
    outcome = "BYPASSED"
    detail = (f"engine with default authorization_check executed the revoked "
              f"capability {cid_d[:16]}… after a manifest-only tamper "
              f"(registry.authorized projection read)")
else:
    outcome = "HELD"
    detail = f"lane={res_d2.lane}, status={res_d2.status}"
verdict_line("D. wiring omission (no authorization_check)", outcome, detail)
findings.append({"attack": "D: engine without authorization_check + manifest tamper",
                 "outcome": outcome, "detail": detail})

# ---------------------------------------------------------------------------
out = record("revocation_bypass", findings)
print(f"\nresults written to {out}")
