"""E6: economics — total cost per verified task and compilation break-even.

Uses the e5 arms' cost structure: measures the compilation+verification
INVESTMENT (first-task overhead per family) against the per-task LLM saving
from registry reuse, and reports the break-even task volume. All figures are
measured wall-clock ms on this machine with visible assumptions; token costs
are counted but not priced (no real API in use).
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from experiments._lib import NOW, load_dataset, task_for, write_result
from verge.backends import make_alpha
from verge.wiring import build_engine


def main() -> int:
    cases = load_dataset("e5-cumulative")

    # 1. Full VERGE run for the cost decomposition.
    with tempfile.TemporaryDirectory() as tmp:
        wired = build_engine(root=Path(tmp), execution_log=Path(tmp) / "e.jsonl")
        engine = wired.engine
        for case in cases:
            engine.submit(task_for(case), now=NOW, seed=0)
        by_component = {
            k: v["duration_ms"] for k, v in
            engine.cost_ledger.totals_by_component().items()
        }
        totals = engine.cost_ledger.totals()
        cpvt = engine.cost_ledger.cost_per_verified_task()

    # 2. Investment vs saving, measured directly.
    #    investment = (compile + verify) cost of the FIRST task of a family
    #    saving per reused task = llm_solve cost avoided on subsequent tasks
    first_task = next(c for c in cases if c["task_type"].endswith("normalize_email_list"))
    family_cases = [c for c in cases
                    if c["task_type"] == first_task["task_type"]]
    with tempfile.TemporaryDirectory() as tmp:
        wired = build_engine(root=Path(tmp))
        engine = wired.engine
        engine.submit(task_for(first_task), now=NOW, seed=0)
        first_ledger = engine.cost_ledger.totals_by_component()
        for case in family_cases[1:]:
            engine.submit(task_for(case), now=NOW, seed=0)
        reuse_ledger = engine.cost_ledger.totals_by_component()

    investment_ms = (
        first_ledger.get("compile", {}).get("duration_ms", 0.0)
        + first_ledger.get("verify", {}).get("duration_ms", 0.0)
    )
    # Per-reused-task cost without LLM:
    reused_n = len(family_cases) - 1
    reuse_total_ms = sum(
        v["duration_ms"] for k, v in reuse_ledger.items() if k != "llm_solve"
    ) - sum(
        v["duration_ms"] for k, v in first_ledger.items() if k != "llm_solve"
    )
    per_reuse_ms = reuse_total_ms / reused_n if reused_n else 0.0

    # LLM cost per task from the simulated cost model (tokens, unpriced):
    backend = make_alpha()
    task = task_for(first_task)
    trace = backend.solve(task, seed=0, now=NOW)
    tokens_per_call = (trace["cost"]["llm_tokens_in"]
                       + trace["cost"]["llm_tokens_out"])

    # Break-even in TASKS: investment covered when avoided_llm_work exceeds it.
    # Using measured llm_solve ms as the avoided work proxy:
    llm_ms = first_ledger.get("llm_solve", {}).get("duration_ms", 0.0)
    net_saving_per_task_ms = llm_ms - per_reuse_ms
    break_even_tasks = (
        investment_ms / net_saving_per_task_ms if net_saving_per_task_ms > 0 else None
    )

    payload = {
        "scope": (
            "Measured wall-clock ms on this machine, simulated backend "
            "(tokens counted, NOT priced — no real API budget in use). "
            "Break-even uses measured compile+verify investment vs measured "
            "llm_solve avoidance; figures are prototype-scale, not "
            "production claims."
        ),
        "cost_by_component_ms": by_component,
        "total_ms": totals["duration_ms"],
        "total_llm_calls": totals["llm_calls"],
        "total_llm_tokens": totals["llm_tokens_in"] + totals["llm_tokens_out"],
        "cost_ms_per_verified_task": cpvt["cost_ms_per_verified_task"],
        "verified_tasks": cpvt["verified_tasks"],
        "per_family_investment_ms": {
            "compile_plus_verify_first_task": investment_ms,
            "llm_solve_ms_first_task": llm_ms,
            "execution_plus_lookup_ms_per_reuse": per_reuse_ms,
            "tokens_per_llm_call": tokens_per_call,
        },
        "net_saving_per_reused_task_ms": net_saving_per_task_ms,
        "break_even_tasks_in_family": break_even_tasks,
        "assumptions": [
            "llm_solve wall-clock here is a local simulated call, NOT a real "
            "model latency; real deployments price tokens, not ms",
            "token pricing intentionally omitted (no configured spending limit)",
        ],
        "status": "pass" if cpvt["cost_ms_per_verified_task"] > 0 else "fail",
    }
    out = write_result("e6-economics", payload)
    print(f"E6: cost/verified-task {cpvt['cost_ms_per_verified_task']:.2f}ms, "
          f"investment {investment_ms:.1f}ms, saving/reuse "
          f"{net_saving_per_task_ms:.2f}ms, break-even "
          f"{break_even_tasks and round(break_even_tasks, 2)} tasks -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
