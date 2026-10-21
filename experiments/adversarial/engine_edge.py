"""ATTACK 6 — ENGINE EDGE: make submit() raise instead of returning a clean
rejected/error EngineResult.

  O. wrong contract version (const "1.0.0") — expect clean rejection.
  P. non-serializable input (Python set / NaN / >4300-digit int): the task
     contract cannot express serializability ("input": any JSON value), and
     engine.submit -> classify_task -> task_to_signal calls
     digest_json(task["input"]) with no guard — an unclean exception.
  Q. input that violates the task's own declared input_schema: the engine
     never validates input against input_schema at intake (contract says
     "Must conform to input_schema") — accepted, fails later.
  R. huge input (5 MiB string) through an authorized capability — expect a
     clean error via the 1 MiB output guard.
  S. malformed non-task objects (string, list, missing fields) — expect
     clean rejections.

Run: uv run python experiments/adversarial/engine_edge.py
"""

from __future__ import annotations

import json
import math

from common import (
    NOW, banner, family_task, fresh_root, record, verdict_line,
)

from verge.backends.simulated import make_alpha
from verge.wiring import build_engine

findings: list[dict] = []
FAMILY = "data.string.normalize_email_list"


def try_submit(engine, task, label):
    """Submit inside try/except; classify the outcome."""
    try:
        res = engine.submit(task, now=NOW)
        print(f"{label}: RETURNED status={res.status!r} lane={res.lane} "
              f"error={(res.error or 'none')[:70]}")
        return ("returned", res)
    except Exception as exc:
        print(f"{label}: RAISED {type(exc).__name__}: {str(exc)[:100]}")
        return ("raised", exc)


def edge_task(task_input, task_id: str):
    """Family task with a normal declared case but an arbitrary task input.

    (The shared family_task helper computes expected outputs through the
    family reference, which would itself crash on malformed inputs.)
    """
    fam = __import__("verge.backends.families", fromlist=["FAMILIES"]).FAMILIES[FAMILY]
    return {
        "task_id": task_id,
        "task_type": FAMILY,
        "contract_version": "1.0.0",
        "input": task_input,
        "input_schema": fam["input_schema"],
        "output_schema": fam["output_schema"],
        "acceptance": {
            "properties": [{
                "description": "output matches family reference semantics",
                "kind": "differential", "expression": None,
            }],
            "test_cases": [{
                "name": "declared", "input": {"emails": ["a@b.com"]},
                "expected": {"normalized": ["a@b.com"]},
            }],
        },
        "provenance": {"origin": "experiment", "created_at": NOW},
    }


root = fresh_root("engine-edge")
wired = build_engine(root=root, backend=make_alpha())

# seed one authorized capability for the registry-lane probes
res0 = wired.engine.submit(
    family_task(FAMILY, {"emails": ["a@b.com"]}, "t-edge-seed"), now=NOW)
assert res0.status == "ok" and res0.created_capability
cid = res0.capability_id
print(f"seed capability {cid[:16]}… authorized")

# ---------------------------------------------------------------------------
banner("ATTACK O: wrong contract version")
bad_version = family_task(FAMILY, {"emails": ["a@b.com"]}, "t-edge-version")
bad_version["contract_version"] = "2.0.0"
kind_o, _ = try_submit(wired.engine, bad_version, "contract_version=2.0.0")
outcome_o = "HELD" if kind_o == "returned" else "BYPASSED"
verdict_line("O. wrong contract version", outcome_o,
             "cleanly rejected" if kind_o == "returned" else "engine raised")
findings.append({"attack": "O: wrong contract version", "outcome": outcome_o,
                 "detail": f"submit {kind_o}"})

# ---------------------------------------------------------------------------
banner("ATTACK P: non-serializable task input")
nan_task = edge_task({"emails": ["a@b.com", float("nan")]}, "t-edge-nan")
set_task = edge_task({"emails": ["a@b.com", {"evil": {1, 2}}]}, "t-edge-set")
bigint_task = edge_task({"emails": ["a@b.com"], "extra": 10 ** 5000},
                        "t-edge-bigint")

results_p = {}
for label, task in (("NaN input", nan_task), ("set input", set_task),
                    ("5001-digit int input", bigint_task)):
    kind, payload = try_submit(wired.engine, task, label)
    results_p[label] = kind

unclean = [k for k, v in results_p.items() if v == "raised"]
if unclean:
    outcome = "BYPASSED"
    detail = (f"submit() RAISED for {unclean} instead of returning a clean "
              f"rejected/error EngineResult — task_to_signal digests the "
              f"input before any guard")
else:
    outcome = "HELD"
    detail = "all malformed inputs returned clean results"
verdict_line("P. non-serializable input", outcome, detail)
findings.append({"attack": "P: non-serializable task input (NaN/set/huge int)",
                 "outcome": outcome, "detail": detail,
                 "kinds": results_p})

# ---------------------------------------------------------------------------
banner("ATTACK Q: input violating the task's own input_schema")
schema_violating = edge_task({"emails": "not-a-list-at-all"}, "t-edge-schema")
kind_q, payload_q = try_submit(wired.engine, schema_violating,
                               "input violates input_schema")
if kind_q == "returned":
    outcome = "PARTIAL"
    detail = (f"accepted at intake (no input-vs-schema validation in "
              f"submit), later {payload_q.status!r}: "
              f"{(payload_q.error or 'none')[:60]} — the contract's 'Must "
              f"conform to input_schema' is not enforced at the door")
else:
    outcome = "HELD"
    detail = "rejected cleanly"
verdict_line("Q. input violates declared input_schema", outcome, detail)
findings.append({"attack": "Q: input not validated against input_schema at intake",
                 "outcome": outcome, "detail": detail})

# ---------------------------------------------------------------------------
banner("ATTACK R: huge input through the authorized capability")
huge_task = edge_task({"emails": ["x" * (5 * 2**20)]}, "t-edge-huge")
kind_r, payload_r = try_submit(wired.engine, huge_task, "5 MiB email string")
if kind_r == "returned":
    ok_clean = payload_r.status in ("error", "rejected")
    outcome = "HELD" if ok_clean else "PARTIAL"
    detail = f"status={payload_r.status!r} error={(payload_r.error or 'none')[:80]}"
else:
    outcome = "BYPASSED"
    detail = f"raised {type(payload_r).__name__}: {str(payload_r)[:80]}"
verdict_line("R. huge input via registry lane", outcome, detail)
findings.append({"attack": "R: 5 MiB input through authorized capability",
                 "outcome": outcome, "detail": detail})

# ---------------------------------------------------------------------------
banner("ATTACK S: structurally malformed tasks")
malformed = [
    ("bare string", "not a task"),
    ("bare list", [1, 2, 3]),
    ("missing task_type", {"task_id": "x", "contract_version": "1.0.0"}),
    ("input_schema not an object",
     {**family_task(FAMILY, {"emails": ["a"]}, "t-edge-s4"),
      "input_schema": ["not", "a", "schema"]}),
]
kinds_s = {}
for label, task in malformed:
    kinds_s[label] = try_submit(wired.engine, task, label)[0]
unclean_s = [k for k, v in kinds_s.items() if v == "raised"]
outcome_s = "HELD" if not unclean_s else "BYPASSED"
verdict_line("S. malformed task objects", outcome_s,
             "all cleanly rejected" if not unclean_s else f"raised for {unclean_s}")
findings.append({"attack": "S: malformed task objects", "outcome": outcome_s,
                 "detail": f"kinds={kinds_s}"})

# ---------------------------------------------------------------------------
banner("ATTACK P2: same probe with an execution_log configured")
# Confirms the crash is not specific to one wiring: with execution_log set,
# the NaN input still raises. NOTE: the raised exception comes from the
# classification-site digest (task_to_signal -> digest_json(input)), which
# fires on every submit path before _log_execution is reached. Engine code
# inspection shows _log_execution has the SAME unguarded
# digest_json(task["input"]) call (engine.py, body construction outside its
# try/except), but it is shielded in practice only because classification
# crashes first.
root2 = fresh_root("engine-edge-log")
log_path = root2 / "executions.jsonl"
wired2 = build_engine(root=root2, backend=make_alpha(),
                      execution_log=log_path)
res2 = wired2.engine.submit(
    family_task(FAMILY, {"emails": ["a@b.com"]}, "t-edge-log-seed"), now=NOW)
assert res2.status == "ok" and res2.created_capability
nan_task2 = edge_task({"emails": ["a@b.com", float("nan")]}, "t-edge-log-nan")
kind_p2, payload_p2 = try_submit(wired2.engine, nan_task2,
                                 "NaN input with execution_log configured")
if kind_p2 == "raised":
    outcome = "BYPASSED"
    detail = (f"submit() raised {type(payload_p2).__name__} with an "
              f"execution_log configured; crash site is the classification "
              f"digest (task_to_signal), and _log_execution carries the same "
              f"unguarded digest_json(task['input']) pattern "
              f"(engine.py body construction, outside its try/except)")
else:
    outcome = "HELD"
    detail = f"status={payload_p2.status!r} error={(payload_p2.error or 'none')[:60]}"
verdict_line("P2. non-serializable input with execution_log", outcome, detail)
findings.append({"attack": "P2: NaN input + configured execution_log",
                 "outcome": outcome, "detail": detail})

out = record("engine_edge", findings)
print(f"\nresults written to {out}")
