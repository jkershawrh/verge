"""E9: multi-proposer pooling with cheap-first fallback.

Phase A (pooling): one shared registry; proposers in order [granite3.3:8b,
qwen2.5:7b, racmaas:claude-haiku-4-5]. Each proposer gets a FRESH engine on
the SAME registry root — capabilities closed by a predecessor are served by
registry hit (zero LLM), so the fallback strategy emerges from the
architecture. The frontier model is invoked only where locals failed.

Phase B (equivalence): isolated per-proposer registries (e1-real pattern);
pairwise behavioral equivalence of independently admitted capabilities on
the frozen cases.

Run: uv run python -m experiments.e9_proposer_pooling.run
"""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

from experiments._lib import NOW, load_dataset, task_for, write_result
from experiments.e1_real.run import _run_model
from verge.backends import make_backend
from verge.backends.families import FAMILIES
from verge.wiring import build_engine

PROPOSER_ORDER = ["granite3.3:8b", "qwen2.5:7b", "racmaas:claude-haiku-4-5"]


def _phase_a(cases: list[dict]) -> dict:
    """Pooled registry, cheap-first fallback, per-proposer fresh engines."""
    closed_by: dict[str, str] = {}
    per_proposer = {}
    with tempfile.TemporaryDirectory() as tmp:
        for proposer in PROPOSER_ORDER:
            wired = build_engine(
                root=Path(tmp),
                backend=make_backend(proposer, max_attempts=3, timeout_s=300),
                execution_log=Path(tmp) / "exec.jsonl",
            )
            engine = wired.engine
            t0 = time.time()
            families_closed_here = []
            for family in sorted(FAMILIES):
                fam = FAMILIES[family]
                warm = task_for({
                    "case_id": f"warm-{family}", "task_type": family,
                    "input": fam["example_input"],
                    "expected": fam["reference"](fam["example_input"]),
                })
                r = engine.submit(warm, now=NOW, seed=0)
                if r.created_capability:
                    closed_by[family] = proposer
                    families_closed_here.append(family)
                elif family in closed_by:
                    pass  # served by predecessor's capability (0 LLM)
            totals = engine.cost_ledger.totals()
            per_proposer[proposer] = {
                "closed": families_closed_here,
                "llm_calls": totals["llm_calls"],
                "llm_tokens": totals["llm_tokens_in"] + totals["llm_tokens_out"],
                "duration_s": round(time.time() - t0, 1),
            }
            print(f"[e9-A] {proposer}: closed {families_closed_here} "
                  f"({totals['llm_calls']} calls)", flush=True)

        # Final reuse sweep: all 50 frozen cases through the pool.
        reuse_engine = build_engine(
            root=Path(tmp),
            backend=make_backend(PROPOSER_ORDER[-1], max_attempts=3,
                                 timeout_s=300),
        ).engine
        correct = 0
        reuse_llm = 0
        for case in cases:
            r = reuse_engine.submit(task_for(case), now=NOW, seed=0)
            reuse_llm += r.llm_calls
            correct += r.status == "ok" and r.output == case["expected"]
    return {
        "closed_by": closed_by,
        "union_coverage": f"{len(closed_by)}/{len(FAMILIES)}",
        "per_proposer": per_proposer,
        "reuse_correct": f"{correct}/{len(cases)}",
        "reuse_llm_calls": reuse_llm,
    }


def _phase_b(cases: list[dict]) -> dict:
    """Isolated per-proposer runs; pairwise equivalence of admitted graphs."""
    graphs_by_proposer: dict[str, dict] = {}
    for proposer in PROPOSER_ORDER:
        print(f"[e9-B] isolated run: {proposer} ...", flush=True)
        outcome = _run_model(proposer, cases)
        graphs_by_proposer[proposer] = outcome.pop("_admitted_graphs")

    from verge.runtime import execute_graph

    pairs = {}
    names = PROPOSER_ORDER
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = names[i], names[j]
            per_family = {}
            for family in sorted(FAMILIES):
                ga = graphs_by_proposer[a].get(family)
                gb = graphs_by_proposer[b].get(family)
                if not (ga and gb):
                    per_family[family] = "not comparable"
                    continue
                fam_cases = [c for c in cases if c["task_type"] == family]
                agree = 0
                for case in fam_cases:
                    oa = execute_graph(ga, case["input"])
                    ob = execute_graph(gb, case["input"])
                    agree += (oa.status == "ok" and ob.status == "ok"
                              and oa.output == ob.output)
                per_family[family] = f"{agree}/{len(fam_cases)}"
            pairs[f"{a} vs {b}"] = per_family
    return pairs


def main() -> int:
    cases = load_dataset("e1-sim")
    phase_a = _phase_a(cases)
    phase_b = _phase_b(cases)

    coverage = phase_a["union_coverage"]
    payload = {
        "scope": (
            "REAL models (two local 7-8b families + frontier haiku via "
            "racmaas, D-015 bounded use). Frozen dataset; temperature 0; "
            "hardware-nondeterministic rates. Phase A: pooled registry with "
            "cheap-first fallback (fresh engine per proposer on one root — "
            "predecessor capabilities serve by registry hit). Phase B: "
            "isolated per-proposer registries, pairwise behavioral "
            "equivalence of independently admitted graphs."
        ),
        "backend_kind": "real-api",
        "phase_a_pooling": phase_a,
        "phase_b_equivalence": phase_b,
        "thresholds": {
            "union_coverage == 1.0": coverage == "5/5",
            "reuse_zero_llm": phase_a["reuse_llm_calls"] == 0,
            "equivalence_reported": True,
        },
        "status": "pass" if (coverage == "5/5"
                             and phase_a["reuse_llm_calls"] == 0) else "fail",
    }
    out = write_result("e9-proposer-pooling", payload)
    print(f"[e9] coverage {coverage}, reuse {phase_a['reuse_correct']} "
          f"({phase_a['reuse_llm_calls']} llm) -> {out}")
    return 0 if payload["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
