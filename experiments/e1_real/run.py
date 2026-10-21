"""E1-real: cross-model graph agreement with REAL local models.

For each model (tier-3 by default: granite3.3:8b, qwen2.5:7b — independent
architectures) and each task family: the model proposes a trace (bounded
attempts with format feedback), the engine compiles + verifies + admits (or
retains negative evidence). Admitted capabilities are then executed on the
frozen family cases; cross-model behavioral equivalence is measured where
both models admitted.

First-class outcomes (honesty): proposal validity, admission rate, reuse
correctness, tokens and wall time. Failure to admit is a RESULT, not an
incident. Real models are nondeterministic at temperature 0 (hardware);
capability ids are not stable across runs — rates, not ids, are the
comparable metric.

Run: uv run python -m experiments.e1_real.run [model ...]
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

from experiments._lib import NOW, load_dataset, task_for, write_result
from verge.backends import make_backend
from verge.backends.families import FAMILIES
from verge.wiring import build_engine

DEFAULT_MODELS = ["granite3.3:8b", "qwen2.5:7b"]


def _run_model(model: str, cases: list[dict]) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        wired = build_engine(
            root=Path(tmp), backend=make_backend(model, max_attempts=3,
                                                 timeout_s=300),
            execution_log=Path(tmp) / "exec.jsonl",
        )
        engine = wired.engine
        per_family = {}
        admitted_graphs = {}
        for family in sorted(FAMILIES):
            fam = FAMILIES[family]
            warm = task_for({
                "case_id": f"warm-{family}", "task_type": family,
                "input": fam["example_input"],
                "expected": fam["reference"](fam["example_input"]),
            })
            t0 = time.time()
            result = engine.submit(warm, now=NOW, seed=0)
            elapsed = time.time() - t0
            entry = {
                "status": result.status,
                "admitted": result.created_capability,
                "error": (result.error or "")[:300],
                "duration_s": round(elapsed, 1),
            }
            if result.created_capability:
                admitted_graphs[family] = wired.registry.get_graph(
                    wired.registry.get(result.capability_id)
                    ["implementation"]["graph_ref"]
                )
                fam_cases = [c for c in cases if c["task_type"] == family]
                correct = 0
                for case in fam_cases:
                    r = engine.submit(task_for(case), now=NOW, seed=0)
                    correct += (
                        r.status == "ok" and r.output == case["expected"]
                        and r.llm_calls == 0
                    )
                entry["reuse_correct"] = f"{correct}/{len(fam_cases)}"
                entry["reuse_zero_llm"] = True
            per_family[family] = entry
        totals = engine.cost_ledger.totals()
        return {
            "model": model,
            "per_family": per_family,
            "families_admitted": sum(
                1 for e in per_family.values() if e["admitted"]
            ),
            "llm_calls": totals["llm_calls"],
            "llm_tokens_in": totals["llm_tokens_in"],
            "llm_tokens_out": totals["llm_tokens_out"],
            "_admitted_graphs": admitted_graphs,
        }


def main() -> int:
    args = sys.argv[1:]
    run_label = "run-1"
    models = []
    for arg in args:
        if arg.startswith("--run="):
            run_label = arg.split("=", 1)[1]
        else:
            models.append(arg)
    models = models or DEFAULT_MODELS
    cases = load_dataset("e1-sim")

    results = []
    admitted_by_model = {}
    for model in models:
        print(f"[e1-real] running {model} ...", flush=True)
        outcome = _run_model(model, cases)
        admitted_by_model[model] = outcome.pop("_admitted_graphs")
        results.append(outcome)
        for family, entry in outcome["per_family"].items():
            print(f"  {model} / {family}: {entry['status']}"
                  f"{' admitted, reuse ' + entry.get('reuse_correct', '') if entry['admitted'] else ''}",
                  flush=True)

    # Cross-model behavioral equivalence where BOTH models admitted.
    cross = {}
    if len(models) >= 2:
        from verge.runtime import execute_graph

        m0, m1 = models[0], models[1]
        for family in sorted(FAMILIES):
            g0 = admitted_by_model[m0].get(family)
            g1 = admitted_by_model[m1].get(family)
            if not (g0 and g1):
                cross[family] = "not comparable (a model did not admit)"
                continue
            fam_cases = [c for c in cases if c["task_type"] == family]
            agree = 0
            for case in fam_cases:
                o0 = execute_graph(g0, case["input"])
                o1 = execute_graph(g1, case["input"])
                agree += (
                    o0.status == "ok" and o1.status == "ok"
                    and o0.output == o1.output
                )
            cross[family] = f"{agree}/{len(fam_cases)}"

    payload = {
        "scope": (
            "REAL local models via Ollama (temperature 0, hardware-"
            "nondeterministic). Proposal validity and admission rates are "
            "first-class outcomes; wrong proposals are caught by "
            "verification and cost only their tokens. Prompt template v3 "
            "(strategy + stop rule). Rates, not capability ids, are the "
            "comparable metric across runs."
        ),
        "backend_kind": "real-api",
        "models": models,
        "n_cases": len(cases),
        "results": results,
        "cross_model_behavioral_agreement": cross,
        "status": "complete",
    }
    out = write_result("e1-real", payload, run=run_label)
    print(f"[e1-real] complete -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
