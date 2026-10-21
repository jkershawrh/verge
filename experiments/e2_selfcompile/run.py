"""E2: self-compiling agent workflows.

Full engine over the frozen e2 dataset: the first case of each family is
solved by the backend, compiled, verified, promoted, and executed; every
subsequent case of the family executes from the registry with zero LLM
calls. Measures output correctness, LLM avoidance, and cost decomposition.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from experiments._lib import NOW, load_dataset, task_for, write_result
from verge.wiring import build_engine


def main() -> int:
    cases = load_dataset("e2-selfcompile")
    with tempfile.TemporaryDirectory() as tmp:
        wired = build_engine(root=Path(tmp), execution_log=Path(tmp) / "exec.jsonl")
        engine = wired.engine

        seen: set[str] = set()
        llm_calls = 0
        correct = 0
        mismatch = []
        for case in cases:
            task = task_for(case)
            r = engine.submit(task, now=NOW, seed=0)
            llm_calls += r.llm_calls
            if r.status == "ok" and r.output == case["expected"]:
                correct += 1
            else:
                mismatch.append(case["case_id"])
            seen.add(case["task_type"])

    totals = engine.cost_ledger.totals()
    by_component = engine.cost_ledger.totals_by_component()
    cpvt = engine.cost_ledger.cost_per_verified_task()

    correctness = correct / len(cases)
    payload = {
        "scope": (
            "Simulated backend; single engine instance; frozen dataset. "
            "Output correctness against reference expectations; LLM-call "
            "avoidance after first case per family."
        ),
        "backend_kind": "simulated",
        "n_cases": len(cases),
        "n_families": len(seen),
        "output_match_rate": correctness,
        "total_llm_calls": llm_calls,
        "llm_calls_per_family_expected": len(seen),
        "subsequent_llm_calls": llm_calls - len(seen),
        "mismatched_cases": mismatch,
        "cost_totals_ms": totals["duration_ms"],
        "cost_by_component_ms": {
            k: v["duration_ms"] for k, v in by_component.items()
        },
        "cost_per_verified_task_ms": cpvt["cost_ms_per_verified_task"],
        "thresholds": {
            "output_match_rate == 1.0": correctness == 1.0,
            "subsequent_llm_calls == 0": llm_calls == len(seen),
        },
        "status": "pass" if (correctness == 1.0 and llm_calls == len(seen)) else "fail",
    }
    out = write_result("e2-selfcompile", payload)
    print(f"E2: correctness {correctness:.2%}, llm calls {llm_calls} "
          f"(expected {len(seen)}), cost/task {cpvt['cost_ms_per_verified_task']:.2f}ms "
          f"-> {out}")
    return 0 if payload["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
