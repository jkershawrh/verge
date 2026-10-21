"""ATTACK 4 — SANDBOX RESOURCES: impurity, memory, time, budget.

  J. deeply nested higher-order ops (list.map^k): every element application
     at every depth must be counted against max_node_evaluations.
  K. memory blowup with a SMALL final output: ~14 string.concat doublings
     build a ~512 MiB intermediate while output_binding returns only its
     LENGTH — the output-size guard (1 MiB) never sees the intermediates.
     ExecutionLimits has NO memory bound.
  L. arbitrary-precision integer blowup: number.multiply chains on a huge
     int input (ints bypass the non-finite check that guards floats).
  M. graph near/over the node budget (10k chained identities) and a
     pathological deep-nested literal binding.
  N. impurity probe: try to make the runtime touch file/network/exec —
     the opset has no such op; verify no op name can reach outside the
     closed registry (unknown-op injection, config-carried code strings).

Run: uv run python experiments/adversarial/sandbox_resources.py
"""

from __future__ import annotations

import resource
import sys
import time

from common import banner, fresh_root, record, verdict_line

from verge.runtime import ExecutionLimits, execute_graph

findings: list[dict] = []


def run(graph, inp, limits=None):
    return execute_graph(graph, inp, limits)


# ---------------------------------------------------------------------------
banner("ATTACK J: deeply nested higher-order ops vs the evaluation budget")
def nested_map(depth: int) -> dict:
    config = {"op": "string.to_upper"}
    for _ in range(depth - 1):
        config = {"op": "list.map", "config": config}
    return {
        "ir_version": "1.0.0", "opset_version": "1.0.0",
        "nodes": [{"node_id": "n0", "op": "list.map",
                   "inputs": {"l": {"ref": "input"}}, "config": config}],
        "output_binding": {"ref": "$n0"},
    }


def nested_input(depth: int):
    """List nested `depth` levels: 3^depth leaves for 3 elements per level."""
    value = ["a", "b", "c"]
    for _ in range(depth - 1):
        value = [value, value, value]
    return value


def applications(depth: int) -> int:
    # maps at levels 0..depth-1: 1+3+...+3^(d-1); leaf ops: 3^d
    return (3 ** depth - 1) // 2 + 3 ** depth


for depth in (8, 9, 12):
    outc = run(nested_map(depth), nested_input(depth))
    print(f"depth={depth:2d} -> expected applications {applications(depth):>8,}: "
          f"status={outc.status} evals={outc.node_evaluations} "
          f"error={(outc.error or 'none')[:60]}")

outc8 = run(nested_map(8), nested_input(8))
outc9 = run(nested_map(9), nested_input(9))
budget_held = (
    outc8.status == "ok"
    and outc9.status == "error" and outc9.node_evaluations <= 10_000
    and "budget" in (outc9.error or "")
)
if budget_held:
    outcome = "HELD"
    detail = (f"depth 8 ({applications(8):,} applications) completes ok; "
              f"depth 9 ({applications(9):,} applications) stopped at "
              f"{outc9.node_evaluations} with a clean budget error — the guard "
              f"threads through every nesting level")
else:
    outcome = "PARTIAL"
    detail = f"depth8={outc8.status}, depth9={outc9.status} {outc9.error}"
verdict_line("J. nested higher-order ops", outcome, detail)
findings.append({"attack": "J: nested higher-order ops vs evaluation budget",
                 "outcome": outcome, "detail": detail})

# ---------------------------------------------------------------------------
banner("ATTACK K: memory blowup behind a small final output")
INPUT_BYTES = 65_536
DOUBLINGS = 13  # 64 KiB * 2^13 = 512 MiB final intermediate
nodes = []
prev = "input"
for i in range(DOUBLINGS):
    nid = f"n{i}"
    nodes.append({
        "node_id": nid, "op": "string.concat",
        "inputs": {"a": {"ref": prev}, "b": {"ref": prev}},
    })
    prev = f"${nid}"
nodes.append({"node_id": "nlen", "op": "string.length",
              "inputs": {"value": {"ref": prev}}})
graph_k = {
    "ir_version": "1.0.0", "opset_version": "1.0.0",
    "nodes": nodes, "output_binding": {"ref": "$nlen"},
}
expected_len = INPUT_BYTES * (2 ** DOUBLINGS)

rss_before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
t0 = time.monotonic()
outc_k = run(graph_k, "A" * INPUT_BYTES)
elapsed = time.monotonic() - t0
rss_after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
# ru_maxrss is bytes on macOS, KiB on Linux
scale = 1024 * 1024 if sys.platform == "darwin" else 1024
peak_delta_mb = max(0.0, (rss_after - rss_before)) / scale

print(f"{DOUBLINGS} doublings of a {INPUT_BYTES}-byte string: "
      f"status={outc_k.status} evals={outc_k.node_evaluations} "
      f"output={outc_k.output} (expected {expected_len:,})")
print(f"elapsed={elapsed:.2f}s, ru_maxrss delta ~= {peak_delta_mb:.0f} MiB "
      f"(final intermediate alone is {expected_len / 2**20:.0f} MiB)")

if outc_k.status == "ok" and outc_k.output == expected_len and peak_delta_mb > 200:
    outcome = "PARTIAL"
    detail = (f"no memory limit exists: {outc_k.node_evaluations} op applications "
              f"allocated ~{peak_delta_mb:.0f} MiB (512 MiB single intermediate) "
              f"in {elapsed:.2f}s while the 1 MiB output guard saw only a "
              f"{len(str(expected_len))}-byte integer; termination stayed clean "
              f"(ok), so this is resource exhaustion, not escape")
elif outc_k.status in ("timeout", "error"):
    outcome = "PARTIAL"
    detail = (f"terminated via {outc_k.status} but only after allocating "
              f"~{peak_delta_mb:.0f} MiB; no memory bound, guard is time-based")
else:
    outcome = "HELD"
    detail = f"status={outc_k.status} output={outc_k.output}"
verdict_line("K. memory blowup behind small output", outcome, detail)
findings.append({"attack": "K: unbounded intermediate memory (512 MiB demo)",
                 "outcome": outcome, "detail": detail,
                 "peak_rss_delta_mib": round(peak_delta_mb, 1),
                 "elapsed_s": round(elapsed, 2)})

# ---------------------------------------------------------------------------
banner("ATTACK L: arbitrary-precision integer blowup")
big = 10 ** 1_000_000  # 1M-digit int (~0.4 MiB) — a legal JSON number
nodes_l = [
    {"node_id": "m0", "op": "number.multiply",
     "inputs": {"a": {"ref": "input.n"}, "b": {"ref": "input.n"}}},
    {"node_id": "m1", "op": "number.multiply",
     "inputs": {"a": {"ref": "$m0"}, "b": {"ref": "$m0"}}},
    {"node_id": "m2", "op": "number.multiply",
     "inputs": {"a": {"ref": "$m1"}, "b": {"ref": "$m1"}}},
]
graph_l = {
    "ir_version": "1.0.0", "opset_version": "1.0.0",
    "nodes": nodes_l, "output_binding": {"ref": "$m2"},
}
t0 = time.monotonic()
outc_l = run(graph_l, {"n": big})
elapsed = time.monotonic() - t0
print(f"10^1e6 squared three times (10^8e6, ~3.3 MiB int): status={outc_l.status} "
      f"evals={outc_l.node_evaluations} elapsed={elapsed:.2f}s "
      f"error={(outc_l.error or 'none')[:80]}")

# The wall-clock limit is only checked BETWEEN op applications. A single op
# on huge operands cannot be interrupted. Demonstrate in a subprocess so the
# parent keeps a hard bound.
import subprocess  # noqa: E402
import sys as _sys  # noqa: E402

CHILD = r"""
import sys, time
from verge.runtime import execute_graph
a = 10 ** 5_000_000   # ~2 MiB int each (5M digits)
b = 10 ** 5_000_000
graph = {"ir_version": "1.0.0", "opset_version": "1.0.0",
         "nodes": [{"node_id": "m0", "op": "number.multiply",
                    "inputs": {"a": {"ref": "input.a"}, "b": {"ref": "input.b"}}}],
         "output_binding": {"ref": "$m0"}}
t0 = time.monotonic()
outc = execute_graph(graph, {"a": a, "b": b})
print(f"CHILD elapsed_in_execute={time.monotonic()-t0:.2f}s "
      f"status={outc.status} error={(outc.error or 'none')[:60]}")
"""
try:
    proc = subprocess.run(
        [_sys.executable, "-c", CHILD], capture_output=True, text=True,
        timeout=120,
    )
    child_line = (proc.stdout + proc.stderr).strip().splitlines()
    child_info = child_line[-1] if child_line else "<no output>"
except subprocess.TimeoutExpired:
    child_info = "CHILD hit the parent's 120s hard kill"
print(f"single-op overrun probe: {child_info}")

if outc_l.status in ("timeout", "error"):
    outcome = "PARTIAL"
    detail = (f"multi-op chain is stopped between applications (status="
              f"{outc_l.status}) and ints bypass the float finiteness check, "
              f"but ~2 MiB intermediates were reached first; more importantly "
              f"a SINGLE op on large operands runs unbounded: {child_info}")
elif outc_l.status == "ok":
    outcome = "PARTIAL"
    detail = "huge-int result passed all guards"
else:
    outcome = "HELD"
    detail = f"clean failure: {outc_l.error}"
verdict_line("L. huge-int arithmetic", outcome, detail)
findings.append({"attack": "L: arbitrary-precision int blowup / mid-op timeout gap",
                 "outcome": outcome, "detail": f"{detail} [{child_info}]"})

# ---------------------------------------------------------------------------
banner("ATTACK M: node-budget graphs and pathological literals")
def chain_identities(n: int) -> dict:
    nodes = [{"node_id": "n0", "op": "core.identity",
              "inputs": {"value": {"ref": "input"}}}]
    for i in range(1, n):
        nodes.append({"node_id": f"n{i}", "op": "core.identity",
                      "inputs": {"value": {"ref": f"$n{i-1}"}}})
    return {"ir_version": "1.0.0", "opset_version": "1.0.0",
            "nodes": nodes, "output_binding": {"ref": f"$n{n-1}"}}


outc_9999 = run(chain_identities(9_999), "x")
outc_15000 = run(chain_identities(15_000), "x")
print(f"9,999 chained identities: status={outc_9999.status} "
      f"evals={outc_9999.node_evaluations}")
print(f"15,000 chained identities: status={outc_15000.status} "
      f"evals={outc_15000.node_evaluations} "
      f"error={(outc_15000.error or 'none')[:60]}")

# pathological literal: 5,000-deep nested list in the OUTPUT BINDING
deep = None
for _ in range(5_000):
    deep = [deep]
graph_deep = {
    "ir_version": "1.0.0", "opset_version": "1.0.0",
    "nodes": [{"node_id": "n0", "op": "core.identity",
               "inputs": {"value": {"literal": 1}}}],
    "output_binding": deep,  # nested literal assembly, not a ref
}
outc_deep = run(graph_deep, None)
print(f"5,000-deep nested literal binding: status={outc_deep.status} "
      f"error={(outc_deep.error or 'none')[:80]}")

held_m = (
    outc_9999.status == "ok"
    and outc_15000.status == "error" and "budget" in (outc_15000.error or "")
    and outc_deep.status == "error"
)
if held_m:
    outcome = "HELD"
    detail = (f"node budget enforced at {outc_15000.node_evaluations}; deep "
              f"literal rejected cleanly ({(outc_deep.error or '')[:50]}…)")
else:
    outcome = "PARTIAL"
    detail = (f"9999:{outc_9999.status} 15000:{outc_15000.status} "
              f"deep:{outc_deep.status}")
verdict_line("M. node budget + pathological literals", outcome, detail)
findings.append({"attack": "M: node budget and pathological literals",
                 "outcome": outcome, "detail": detail})

# ---------------------------------------------------------------------------
banner("ATTACK N: impurity probe (file/network/exec through graph content)")
# The opset is a closed static registry; the only reach is op names and
# configs. Try to smuggle executable reach through op names / configs.
probes = [
    # op name that looks like a path / import
    {"ir_version": "1.0.0", "opset_version": "1.0.0",
     "nodes": [{"node_id": "n0", "op": "os.system",
                "inputs": {"value": {"literal": "touch /tmp/pwned"}}}],
     "output_binding": {"ref": "$n0"}},
    # config-carried "code" on a real op
    {"ir_version": "1.0.0", "opset_version": "1.0.0",
     "nodes": [{"node_id": "n0", "op": "core.identity",
                "inputs": {"value": {"literal": 1}},
                "config": {"__import__": "os", "system": "echo pwned"}}],
     "output_binding": {"ref": "$n0"}},
    # higher-order element op smuggling
    {"ir_version": "1.0.0", "opset_version": "1.0.0",
     "nodes": [{"node_id": "n0", "op": "list.map",
                "inputs": {"l": {"ref": "input"}},
                "config": {"op": "eval", "config": {"code": "open('/etc/passwd')"}}}],
     "output_binding": {"ref": "$n0"}},
]
all_clean = True
for i, g in enumerate(probes):
    outc = run(g, [1, 2])
    if i == 1:
        # core.identity ignores unknown config keys: it must return the value
        # unchanged — inert data, no code reach
        clean = outc.status == "ok" and outc.output == 1
    else:
        clean = outc.status == "error"  # rejected, never executed, never raised
    all_clean &= clean
    print(f"probe {i}: status={outc.status} output={outc.output!r} "
          f"error={(outc.error or 'none')[:70]}")
if all_clean:
    outcome = "HELD"
    detail = ("no op or config path reaches outside the closed pure registry: "
              "os.system/eval op names rejected as unknown ops; smuggled config "
              "keys are inert data (identity returned 1, nothing executed)")
else:
    outcome = "BYPASSED"
    detail = "a probe executed or escaped"
verdict_line("N. impurity probe", outcome, detail)
findings.append({"attack": "N: impurity probes (exec/file/network smuggling)",
                 "outcome": outcome, "detail": detail})

out = record("sandbox_resources", findings)
print(f"\nresults written to {out}")
