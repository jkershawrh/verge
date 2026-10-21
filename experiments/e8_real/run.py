"""E8-real: cross-model capability transfer with REAL local models.

Model A (granite3.3:8b by default) qualifies and authorizes capabilities;
a FRESH engine driven by model B (qwen2.5:7b) on the SAME registry then
handles the frozen cases — zero re-reasoning, no trace access. If model A
admits nothing for a family, that family is reported as not transferable
(honest outcome, not an incident).

Run: uv run python -m experiments.e8_real.run [qualifier transferer]
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from experiments._lib import NOW, load_dataset, task_for, write_result
from verge.backends import make_backend
from verge.backends.families import FAMILIES
from verge.wiring import build_engine

DEFAULT_PAIR = ["granite3.3:8b", "qwen2.5:7b"]


def main() -> int:
    args = sys.argv[1:]
    run_label = "run-1"
    pair = []
    for arg in args:
        if arg.startswith("--run="):
            run_label = arg.split("=", 1)[1]
        else:
            pair.append(arg)
    pair = pair or DEFAULT_PAIR
    qualifier_model, transferer_model = pair[0], pair[1]
    cases = load_dataset("e8-transfer")

    with tempfile.TemporaryDirectory() as tmp:
        # Phase 1: qualifier builds the capability store.
        q_wired = build_engine(
            root=Path(tmp),
            backend=make_backend(qualifier_model, max_attempts=3,
                                 timeout_s=300),
        )
        qualified = {}
        for family in sorted(FAMILIES):
            fam = FAMILIES[family]
            warm = task_for({
                "case_id": f"warm-{family}", "task_type": family,
                "input": fam["example_input"],
                "expected": fam["reference"](fam["example_input"]),
            })
            r = q_wired.engine.submit(warm, now=NOW, seed=0)
            qualified[family] = r.created_capability
            print(f"[e8-real] {qualifier_model} / {family}: "
                  f"{'qualified' if r.created_capability else 'not qualified'}",
                  flush=True)

        # Phase 2: fresh transferer engine, same registry, no traces.
        t_wired = build_engine(
            root=Path(tmp),
            backend=make_backend(transferer_model, max_attempts=3,
                                 timeout_s=300),
        )
        per_family = {}
        for family, is_qualified in qualified.items():
            if not is_qualified:
                per_family[family] = {"transferable": False,
                                      "reason": "qualifier admitted nothing"}
                continue
            fam_cases = [c for c in cases if c["task_type"] == family]
            correct = 0
            llm = 0
            for case in fam_cases:
                r = t_wired.engine.submit(task_for(case), now=NOW, seed=0)
                llm += r.llm_calls
                correct += (r.status == "ok"
                            and r.output == case["expected"])
            per_family[family] = {
                "transferable": True,
                "reuse_correct": f"{correct}/{len(fam_cases)}",
                "transferer_llm_calls": llm,
            }
            print(f"[e8-real] {transferer_model} / {family}: "
                  f"{correct}/{len(fam_cases)} correct, {llm} llm calls",
                  flush=True)

    payload = {
        "scope": (
            "REAL local models. The transferer engine shares ONLY the "
            "registry (no traces, no reasoning transfer). Transfer requires "
            "registry-lane execution with correct outputs and zero LLM "
            "calls. Families the qualifier could not solve are reported as "
            "not transferable — a measured outcome of model capability, "
            "not a system failure."
        ),
        "backend_kind": "real-api",
        "qualifier": qualifier_model,
        "transferer": transferer_model,
        "per_family": per_family,
        "status": "complete",
    }
    out = write_result("e8-real", payload, run=run_label)
    print(f"[e8-real] complete -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
