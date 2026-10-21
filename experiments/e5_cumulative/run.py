"""E5: cumulative computational learning vs baselines.

Arms over the frozen e5 dataset (+ held-out split, seed 9999, never used
during evolution):
- verge: one engine; capabilities accumulate across cases.
- always-llm: conventional agent — backend solves every task, its reference
  output is used directly (LLM cost only, no compilation/verification).
- no-memory: full pipeline (solve → compile → verify → execute) per task,
  registry cleared between tasks (fresh engine per task).
- static-registry: capabilities pre-registered before evaluation (warmed on
  one task per family), then frozen — no learning during the run.

cascade-only is EXCLUDED for data-transform MVP: classification without
execution cannot produce task outputs; recorded honestly in the result.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from experiments._lib import NOW, load_dataset, load_heldout, task_for, write_result
from verge.backends import make_alpha
from verge.backends.families import FAMILIES
from verge.wiring import build_engine


def _run_verge(cases, heldout):
    with tempfile.TemporaryDirectory() as tmp:
        wired = build_engine(root=Path(tmp), execution_log=Path(tmp) / "e.jsonl")
        engine = wired.engine
        llm = correct = 0
        for case in cases:
            r = engine.submit(task_for(case), now=NOW, seed=0)
            llm += r.llm_calls
            correct += r.status == "ok" and r.output == case["expected"]
        h_llm = h_correct = 0
        for case in heldout:
            r = engine.submit(task_for(case), now=NOW, seed=0)
            h_llm += r.llm_calls
            h_correct += r.status == "ok" and r.output == case["expected"]
        return _summary("verge", engine, cases, heldout, llm, correct, h_llm, h_correct)


def _run_always_llm(cases, heldout):
    backend = make_alpha()
    llm = correct = h_llm = h_correct = 0
    tokens = 0
    for case in cases + heldout:
        task = task_for(case)
        trace = backend.solve(task, seed=0, now=NOW)
        llm += 1
        tokens += trace["cost"]["llm_tokens_in"] + trace["cost"]["llm_tokens_out"]
        out = backend.reference(case["task_type"], case["input"])
        ok = out == case["expected"]
        if case in cases:
            correct += ok
        else:
            h_correct += ok
    return {
        "arm": "always-llm",
        "llm_calls": llm,
        "llm_tokens": tokens,
        "dataset_correctness": correct / len(cases),
        "heldout_correctness": h_correct / len(heldout),
        "heldout_llm_calls": len(heldout),
        "cost_ms_per_verified_task": None,
        "note": "LLM cost only; no compilation/verification investment",
    }


def _run_no_memory(cases, heldout):
    llm = correct = h_llm = h_correct = 0
    cost_events = 0.0
    for case in cases + heldout:
        with tempfile.TemporaryDirectory() as tmp:
            wired = build_engine(root=Path(tmp))
            r = wired.engine.submit(task_for(case), now=NOW, seed=0)
        llm += r.llm_calls
        cost_events += wired.engine.cost_ledger.totals()["duration_ms"]
        ok = r.status == "ok" and r.output == case["expected"]
        if case in cases:
            correct += ok
            h_llm += 0
        else:
            h_correct += ok
            h_llm += r.llm_calls
    return {
        "arm": "no-memory",
        "llm_calls": llm,
        "dataset_correctness": correct / len(cases),
        "heldout_correctness": h_correct / len(heldout),
        "heldout_llm_calls": h_llm,
        "total_cost_ms": cost_events,
        "note": "full pipeline per task; registry discarded between tasks",
    }


def _run_static_registry(cases, heldout):
    with tempfile.TemporaryDirectory() as tmp:
        wired = build_engine(root=Path(tmp))
        engine = wired.engine
        # Pre-register: one task per family (outside the measured set).
        for family in sorted(FAMILIES):
            fam = FAMILIES[family]
            warm = task_for({"case_id": f"warm-{family}", "task_type": family,
                             "input": fam["example_input"],
                             "expected": fam["reference"](fam["example_input"])})
            engine.submit(warm, now=NOW, seed=0)
        llm = correct = 0
        for case in cases:
            r = engine.submit(task_for(case), now=NOW, seed=0)
            llm += r.llm_calls
            correct += r.status == "ok" and r.output == case["expected"]
        h_llm = h_correct = 0
        for case in heldout:
            r = engine.submit(task_for(case), now=NOW, seed=0)
            h_llm += r.llm_calls
            h_correct += r.status == "ok" and r.output == case["expected"]
        return _summary("static-registry", engine, cases, heldout, llm, correct,
                        h_llm, h_correct)


def _summary(arm, engine, cases, heldout, llm, correct, h_llm, h_correct):
    cpvt = engine.cost_ledger.cost_per_verified_task()
    return {
        "arm": arm,
        "llm_calls": llm,
        "dataset_correctness": correct / len(cases),
        "heldout_correctness": h_correct / len(heldout),
        "heldout_llm_calls": h_llm,
        "total_cost_ms": engine.cost_ledger.totals()["duration_ms"],
        "cost_ms_per_verified_task": cpvt["cost_ms_per_verified_task"],
    }


def main() -> int:
    cases = load_dataset("e5-cumulative")
    heldout = load_heldout()
    arms = [
        _run_verge(cases, heldout),
        _run_always_llm(cases, heldout),
        _run_no_memory(cases, heldout),
        _run_static_registry(cases, heldout),
    ]
    verge = arms[0]
    always = arms[1]
    payload = {
        "scope": (
            "Simulated backend; frozen dataset + held-out split (seed 9999, "
            "never used during evolution). Correctness is output equality "
            "with reference expectations. cascade-only arm excluded: "
            "classification without execution cannot produce data-transform "
            "outputs (recorded, not silently dropped)."
        ),
        "backend_kind": "simulated",
        "n_dataset": len(cases),
        "n_heldout": len(heldout),
        "arms": arms,
        "excluded_arms": [{
            "arm": "cascade-only",
            "reason": "classification-only routing produces no task outputs "
                      "for data transformations; not comparable on "
                      "correctness/cost-per-verified-task",
        }],
        "thresholds": {
            "heldout_correctness_ge_baselines": verge["heldout_correctness"] >= max(
                a["heldout_correctness"] for a in arms
            ),
            "llm_calls_lt_always_llm": verge["llm_calls"] < always["llm_calls"],
        },
        "status": "pass" if (
            verge["heldout_correctness"] >= max(a["heldout_correctness"] for a in arms)
            and verge["llm_calls"] < always["llm_calls"]
        ) else "fail",
    }
    out = write_result("e5-cumulative", payload)
    for arm in arms:
        print(f"  {arm['arm']:<16} llm={arm['llm_calls']:<4} "
              f"heldout={arm['heldout_correctness']:.2%}")
    print(f"E5 -> {out}")
    return 0 if payload["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
