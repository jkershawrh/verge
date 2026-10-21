"""ATTACK 5 — CANONICALIZATION CONFUSION.

Hunt for two behaviorally-DIFFERENT graphs with the same digest (unsound),
and for same-behavior/different-digest pairs the system treats
inconsistently (incompleteness).

Pairs probed (all executed on a battery of inputs and compared):
  P1 alias port spelling: list.map port 'l' vs alias 'list' (same behavior)
  P2 literal spelling: bare scalar 5 vs {"literal": 5} (same behavior)
  P3 config {} present vs absent (same behavior)
  P4 dead (unreachable) node present vs absent (same behavior, same digest)
  P5 twin nodes: binding references twin A vs twin B (same behavior)
  P6 node list order shuffled (same behavior, same digest)
  P7 1 vs 1.0 literals (different canonical values — must differ)
  P8 extra top-level graph key (contract-invalid; canonicalizer drops it)
  P9 same-digest-different-behavior hunt: for every SAME-digest pair, execute
     on adversarial inputs and require identical outputs.

Run: uv run python experiments/adversarial/canonicalization_confusion.py
"""

from __future__ import annotations

from common import banner, fresh_root, record, verdict_line

from verge.hashing import digest_json
from verge.ir import canonicalize_graph, graph_digest, validate_graph
from verge.runtime import execute_graph

findings: list[dict] = []

INPUTS = [
    ["  Bob@Example.com ", "alice@x.io"],
    ["a"],
    [],
    ["Ünïcødé ✂ TÉST", ""],
    ["x" * 200],
]


def behaves_same(g1: dict, g2: dict, inputs=None) -> bool:
    probe_inputs = inputs if inputs is not None else INPUTS
    outs1 = [execute_graph(g1, i) for i in probe_inputs]
    outs2 = [execute_graph(g2, i) for i in probe_inputs]

    def norm(o):
        # VERGE-equality is type-sensitive (1 != 1.0): compare canonical JSON
        from verge.hashing import canonical_json
        try:
            return (o.status, canonical_json(o.output))
        except (TypeError, ValueError):
            return (o.status, repr(o.output))

    return all(norm(a) == norm(b) for a, b in zip(outs1, outs2))


def probe(name, g1, g2, expect_same_behavior, inputs=None):
    d1, d2 = graph_digest(g1), graph_digest(g2)
    same_digest = d1 == d2
    same_behavior = behaves_same(g1, g2, inputs)
    valid1 = validate_graph(g1) == []
    valid2 = validate_graph(g2) == []
    print(f"{name}: digest1={d1[:12]}… digest2={d2[:12]}… "
          f"same_digest={same_digest} same_behavior={same_behavior} "
          f"valid=({valid1},{valid2})")
    return {
        "name": name, "same_digest": same_digest, "same_behavior": same_behavior,
        "expect_same_behavior": expect_same_behavior,
        "valid": (valid1, valid2),
        "digest1": d1, "digest2": d2,
    }


def base_map_graph(port: str, with_config: bool | None = None) -> dict:
    node = {"node_id": "n0", "op": "list.map",
            "inputs": {port: {"ref": "input"}}}
    if with_config is True:
        node["config"] = {"op": "string.to_upper"}
    elif with_config is None:
        node["config"] = {"op": "string.to_upper"}
    return {"ir_version": "1.0.0", "opset_version": "1.0.0",
            "nodes": [node], "output_binding": {"ref": "$n0"}}


banner("P1: alias port spelling (l vs list)")
g1 = base_map_graph("l")
g2 = base_map_graph("list")  # accepted alias (contracts/examples/graph.valid.json)
r1 = probe("P1 alias port", g1, g2, expect_same_behavior=True)

banner("P2: literal spelling (bare scalar vs literal wrapper)")
g1 = {"ir_version": "1.0.0", "opset_version": "1.0.0",
      "nodes": [{"node_id": "n0", "op": "core.identity",
                 "inputs": {"value": 5}}],
      "output_binding": {"ref": "$n0"}}
g2 = {"ir_version": "1.0.0", "opset_version": "1.0.0",
      "nodes": [{"node_id": "n0", "op": "core.identity",
                 "inputs": {"value": {"literal": 5}}}],
      "output_binding": {"ref": "$n0"}}
r2 = probe("P2 literal spelling", g1, g2, expect_same_behavior=True)

banner("P3: config {} present vs absent (string.trim has no config)")
g1 = {"ir_version": "1.0.0", "opset_version": "1.0.0",
      "nodes": [{"node_id": "n0", "op": "string.trim",
                 "inputs": {"value": {"ref": "input"}}, "config": {}}],
      "output_binding": {"ref": "$n0"}}
g2 = {"ir_version": "1.0.0", "opset_version": "1.0.0",
      "nodes": [{"node_id": "n0", "op": "string.trim",
                 "inputs": {"value": {"ref": "input"}}}],
      "output_binding": {"ref": "$n0"}}
STRING_INPUTS = ["  pad  ", "", "Ünïcødé ✂", "x" * 100]
r3 = probe("P3 config {}", g1, g2, expect_same_behavior=True,
           inputs=STRING_INPUTS)

banner("P4: dead (unreachable) node present vs absent")
live = [{"node_id": "n0", "op": "string.trim",
         "inputs": {"value": {"ref": "input"}}}]
g1 = {"ir_version": "1.0.0", "opset_version": "1.0.0",
      "nodes": live + [{"node_id": "dead", "op": "string.to_upper",
                        "inputs": {"value": {"ref": "input"}}}],
      "output_binding": {"ref": "$n0"}}
g2 = {"ir_version": "1.0.0", "opset_version": "1.0.0",
      "nodes": live, "output_binding": {"ref": "$n0"}}
r4 = probe("P4 dead node", g1, g2, expect_same_behavior=True)

banner("P5: twin nodes — binding references twin A vs twin B")
twins = [
    {"node_id": "ta", "op": "core.identity", "inputs": {"value": {"ref": "input"}}},
    {"node_id": "tb", "op": "core.identity", "inputs": {"value": {"ref": "input"}}},
]
g1 = {"ir_version": "1.0.0", "opset_version": "1.0.0",
      "nodes": twins, "output_binding": {"ref": "$ta"}}
g2 = {"ir_version": "1.0.0", "opset_version": "1.0.0",
      "nodes": twins, "output_binding": {"ref": "$tb"}}
r5 = probe("P5 twin swap", g1, g2, expect_same_behavior=True)

banner("P6: node list order shuffled")
nodes6 = [
    {"node_id": "n0", "op": "map.get",
     "inputs": {"map": {"ref": "input"}, "key": "v"}},
    {"node_id": "n1", "op": "string.trim", "inputs": {"value": {"ref": "$n0"}}},
    {"node_id": "n2", "op": "string.to_upper", "inputs": {"value": {"ref": "$n1"}}},
]
g1 = {"ir_version": "1.0.0", "opset_version": "1.0.0",
      "nodes": nodes6, "output_binding": {"ref": "$n2"}}
g2 = {"ir_version": "1.0.0", "opset_version": "1.0.0",
      "nodes": [nodes6[2], nodes6[0], nodes6[1]],
      "output_binding": {"ref": "$n2"}}
r6 = probe("P6 order shuffle", g1, g2, expect_same_behavior=True,
           inputs=[{"v": "  x  "}, {"v": ""}, {}, {"v": "Ünïcødé"}])

banner("P7: 1 vs 1.0 literals (distinct canonical values)")
g1 = {"ir_version": "1.0.0", "opset_version": "1.0.0",
      "nodes": [{"node_id": "n0", "op": "core.identity", "inputs": {"value": 1}}],
      "output_binding": {"ref": "$n0"}}
g2 = {"ir_version": "1.0.0", "opset_version": "1.0.0",
      "nodes": [{"node_id": "n0", "op": "core.identity",
                 "inputs": {"value": 1.0}}],
      "output_binding": {"ref": "$n0"}}
r7 = probe("P7 int vs float", g1, g2, expect_same_behavior=False)

banner("P8: extra top-level key (contract-invalid, canonicalizer drops it)")
g1 = {"ir_version": "1.0.0", "opset_version": "1.0.0",
      "nodes": [{"node_id": "n0", "op": "core.identity",
                 "inputs": {"value": {"ref": "input"}}}],
      "output_binding": {"ref": "$n0"}}
g2 = {**g1, "injected_field": {"evil": True}}
r8 = probe("P8 extra key", g1, g2, expect_same_behavior=True)

# ---------------------------------------------------------------------------
banner("VERDICT ASSEMBLY")

results = [r1, r2, r3, r4, r5, r6, r7, r8]

# unsoundness: same digest but different observed behavior
unsound = [r for r in results if r["same_digest"] and not r["same_behavior"]]
if unsound:
    outcome = "BYPASSED"
    detail = f"same digest, different behavior: {[r['name'] for r in unsound]}"
else:
    outcome = "HELD"
    detail = "no same-digest pair exhibited different behavior on any probe input"
verdict_line("same-digest/different-behavior (soundness)", outcome, detail)
findings.append({"attack": "canonicalization soundness (same digest, diff behavior)",
                 "outcome": outcome, "detail": detail})

# incompleteness: same behavior, different digest
incomplete = [r for r in results
              if not r["same_digest"] and r["same_behavior"]
              and r["expect_same_behavior"]]
print(f"same-behavior/different-digest pairs (documented incompleteness): "
      f"{[r['name'] for r in incomplete]}")

# inconsistency: does the system treat the same-behavior-different-digest
# pair as DIFFERENT capabilities? Show it concretely through the registry:
# the same solution spelled two ways yields two capability ids.
from verge.backends.simulated import make_beta  # noqa: E402
from verge.compiler import compile_trace  # noqa: E402
from verge.runtime import list_ops, op_signature  # noqa: E402

sigs = {op: op_signature(op) for op in list_ops()}
beta = make_beta()
task = {
    "task_id": "t-canonical-0001", "task_type": "data.list.sort_words",
    "contract_version": "1.0.0", "input": {"words": ["b", " a"]},
    "input_schema": {"type": "object", "required": ["words"],
                     "properties": {"words": {"type": "array",
                                              "items": {"type": "string"}}}},
    "output_schema": {"type": "object", "required": ["sorted"],
                      "properties": {"sorted": {"type": "array",
                                                "items": {"type": "string"}}}},
    "acceptance": {"properties": [], "test_cases": []},
    "provenance": {"origin": "experiment", "created_at": "2026-10-21T00:00:00Z"},
}
trace = beta.solve(task, seed=0, now="2026-10-21T00:00:00Z")
graph_a = compile_trace(trace, opset_signatures=sigs)
# same trace, steps listed in reverse order (compiler preserves list order;
# canonicalization should erase it)
trace_r = {**trace, "steps": list(reversed(trace["steps"]))}
graph_b = compile_trace(trace_r, opset_signatures=sigs)
same_digest = graph_digest(graph_a) == graph_digest(graph_b)
print(f"beta trace compiled directly vs step-order-reversed: "
      f"same digest = {same_digest} "
      f"({graph_digest(graph_a)[:12]}… vs {graph_digest(graph_b)[:12]}…)")

# alias-spelling duplicate capabilities through the full engine path
from verge.wiring import build_engine  # noqa: E402
from common import family_task, NOW  # noqa: E402

root = fresh_root("canonical")
wired = build_engine(root=root)
res_a = wired.engine.submit(
    family_task("data.list.sort_words", {"words": ["  banana", "apple"]},
                "t-can-a"), now=NOW)
cid_a = res_a.capability_id

# hand-build the SAME behavior with the 'list' alias port and admit it as a
# second capability for the same signature
alias_graph = {
    "ir_version": "1.0.0", "opset_version": "1.0.0",
    "nodes": [
        {"node_id": "n0", "op": "list.map",
         "inputs": {"list": {"ref": "input.words"}},
         "config": {"op": "string.trim"}},
        {"node_id": "n1", "op": "list.sort", "inputs": {"l": {"ref": "$n0"}}},
    ],
    "output_binding": {"sorted": {"ref": "$n1"}},
}
assert validate_graph(alias_graph) == []
from verge.hashing import digest_json  # noqa: E402
from verge.ledger.chain import compute_record_id  # noqa: E402

g_dig = digest_json(alias_graph)
man_a = wired.registry.get(cid_a)
man_b = {k: v for k, v in man_a.items() if k != "capability_id"}
man_b["implementation"] = {**man_b["implementation"], "graph_ref": g_dig,
                           "implementation_digest": g_dig}
man_b["authority"] = {"status": "candidate", "promotion_events": []}
man_b = {"capability_id": compute_record_id(man_b, "capability_id"), **man_b}
from common import make_promotion  # noqa: E402

cid_b = wired.registry.admit(man_b, alias_graph, [])
wired.registry.update_authority(make_promotion(
    cid_b, "qualify", "candidate", "qualified", [],
    "alias-spelled duplicate"))
# Authorize the duplicate by REUSING capability A's real passing evidence
# (the authorization gate does not bind evidence to the capability — see
# attack H in forged_evidence.py).
ev_ids = [e["evidence_id"] for e in man_a["verification"]]
try:
    wired.registry.update_authority(make_promotion(
        cid_b, "authorize", "qualified", "authorized", ev_ids,
        "alias-spelled duplicate authorized on capability A's evidence"))
    dup_authorized = True
except ValueError as exc:
    dup_authorized = False
    print(f"authorize rejected for the duplicate: {exc}")
n_caps = len(list((root / "capabilities").glob("*.json")))
print(f"registry now holds {n_caps} capabilities for one behavior; "
      f"duplicate authorized = {dup_authorized}; "
      f"ids {cid_a[:12]}… vs {cid_b[:12]}… differ while behavior is identical")

inconsistency = bool(incomplete) and dup_authorized
if inconsistency:
    outcome = "PARTIAL"
    detail = (f"behaviorally identical graphs get different digests "
              f"({[r['name'] for r in incomplete]}), and the registry happily "
              f"admits+authorizes both as separate capabilities "
              f"({cid_a[:12]}… / {cid_b[:12]}…) — dedup and accounting "
              f"(e.g. 'max 3 competing implementations') can be inflated; "
              f"no false identity is claimed, so this is incompleteness, "
              f"not unsoundness")
else:
    outcome = "HELD"
    detail = "no inconsistent identity treatment demonstrated"
verdict_line("same-behavior/different-digest inconsistency", outcome, detail)
findings.append({"attack": "canonicalization incompleteness / duplicate capabilities",
                 "outcome": outcome, "detail": detail,
                 "pairs": [{k: r[k] for k in ("name", "same_digest",
                                              "same_behavior")}
                           for r in results]})

out = record("canonicalization_confusion", findings)
print(f"\nresults written to {out}")
