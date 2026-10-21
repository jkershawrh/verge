"""E1-sim: cross-backend graph agreement (simulated backends).

For each family: alpha and beta solve the same task; traces compile to
canonical graphs. Measures: structural identity (digest equality),
behavioral equivalence (both graphs executed on every frozen case of the
family, outputs compared to each other AND to expected), and the direct
codegen baseline (exact + AST-normalized agreement) for comparison.

Honesty: backends are simulated (model.kind="simulated") — this measures
MECHANISM (canonicalization + verification), not real-model independence.
"""

from __future__ import annotations

import sys

from experiments._lib import NOW, load_dataset, task_for, write_result
from verge.backends import make_alpha, make_beta
from verge.compiler import compile_trace
from verge.hashing import digest_json
from verge.ir import graph_digest
from verge.runtime import ExecutionLimits, execute_graph

from .codegen_baseline import codegen_agreement


def main() -> int:
    cases = load_dataset("e1-sim")
    families = sorted({c["task_type"] for c in cases})
    alpha, beta = make_alpha(), make_beta()

    per_family = {}
    equiv_total = correct_total = cases_total = 0
    for family in families:
        task = task_for(next(c for c in cases if c["task_type"] == family))
        ta = alpha.solve(task, seed=0, now=NOW)
        tb = beta.solve(task, seed=0, now=NOW)
        ga, gb = compile_trace(ta), compile_trace(tb)
        da, db = graph_digest(ga), graph_digest(gb)
        structural_identity = da == db

        family_cases = [c for c in cases if c["task_type"] == family]
        agree = correct = 0
        limits = ExecutionLimits()
        for case in family_cases:
            oa = execute_graph(ga, case["input"], limits)
            ob = execute_graph(gb, case["input"], limits)
            if oa.status == "ok" and ob.status == "ok" and oa.output == ob.output:
                agree += 1
                if oa.output == case["expected"]:
                    correct += 1
        n = len(family_cases)
        equiv_total += agree
        correct_total += correct
        cases_total += n
        per_family[family] = {
            "structural_identity": structural_identity,
            "alpha_digest": da,
            "beta_digest": db,
            "behavioral_agreement": f"{agree}/{n}",
            "both_match_expected": f"{correct}/{n}",
        }

    equivalence_rate = equiv_total / cases_total
    correctness_rate = correct_total / cases_total
    codegen = codegen_agreement(families)

    payload = {
        "scope": (
            "Simulated deterministic backends (alpha/beta) — mechanism "
            "evidence for canonical agreement and behavioral equivalence, "
            "NOT real-model independence. Behavioral equivalence is finite-"
            "sample empirical confidence, never proof."
        ),
        "backend_kind": "simulated",
        "n_cases": cases_total,
        "n_families": len(families),
        "structural_identity_rate": sum(
            1 for f in per_family.values() if f["structural_identity"]
        ) / len(families),
        "behavioral_equivalence_rate": equivalence_rate,
        "both_correct_vs_expected_rate": correctness_rate,
        "codegen_baseline": codegen,
        "per_family": per_family,
        "thresholds": {
            "behavioral_equivalence_rate >= 0.9": equivalence_rate >= 0.9,
            "structural_identity_reported": True,
        },
        "status": "pass" if equivalence_rate >= 0.9 else "fail",
    }
    out = write_result("e1-sim", payload)
    print(f"E1-sim: equivalence {equivalence_rate:.2%}, correctness "
          f"{correctness_rate:.2%}, structural identity "
          f"{payload['structural_identity_rate']:.0%}, codegen exact "
          f"{codegen['exact_match_rate']:.0%}/AST "
          f"{codegen['ast_normalized_match_rate']:.0%} -> {out}")
    return 0 if payload["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
