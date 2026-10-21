"""E8: cross-backend capability transfer (simulated).

Alpha qualifies and authorizes capabilities for every family; a FRESH beta
engine on the same registry then handles all frozen cases with zero LLM
calls and no access to alpha's traces. Measures transfer correctness and
re-reasoning avoidance.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from experiments._lib import NOW, load_dataset, task_for, write_result
from verge.backends import make_alpha, make_beta
from verge.backends.families import FAMILIES
from verge.wiring import build_engine


def main() -> int:
    cases = load_dataset("e8-transfer")
    with tempfile.TemporaryDirectory() as tmp:
        # Phase 1: alpha builds the capability store.
        alpha_wired = build_engine(root=Path(tmp))
        for family in sorted(FAMILIES):
            fam = FAMILIES[family]
            warm = task_for({"case_id": f"warm-{family}", "task_type": family,
                             "input": fam["example_input"],
                             "expected": fam["reference"](fam["example_input"])})
            r = alpha_wired.engine.submit(warm, now=NOW, seed=0)
            assert r.status == "ok", f"alpha warm-up failed: {family}"

        # Phase 2: fresh beta engine, same registry, no trace access.
        beta_wired = build_engine(root=Path(tmp), backend=make_beta())
        llm = correct = 0
        mismatches = []
        for case in cases:
            r = beta_wired.engine.submit(task_for(case), now=NOW, seed=0)
            llm += r.llm_calls
            ok = (r.status == "ok" and r.output == case["expected"]
                  and r.lane == "registry")
            correct += ok
            if not ok:
                mismatches.append(case["case_id"])

    correctness = correct / len(cases)
    payload = {
        "scope": (
            "Simulated backends; alpha-authored capabilities executed by a "
            "fresh beta engine instance sharing only the registry (no "
            "traces, no reasoning transfer). Transfer correctness requires "
            "registry-lane execution with correct outputs."
        ),
        "backend_kind": "simulated",
        "n_cases": len(cases),
        "transfer_correctness": correctness,
        "transfer_llm_calls": llm,
        "mismatched_cases": mismatches,
        "thresholds": {
            "transfer_correctness == 1.0": correctness == 1.0,
            "transfer_llm_calls == 0": llm == 0,
        },
        "status": "pass" if correctness == 1.0 and llm == 0 else "fail",
    }
    out = write_result("e8-transfer", payload)
    print(f"E8: transfer correctness {correctness:.2%}, beta llm calls {llm} "
          f"-> {out}")
    return 0 if payload["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
