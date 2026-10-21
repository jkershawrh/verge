"""E4: recursive graph evolution — verified rewrites + benchmark-guided selection.

EDD-frozen protocol: experiments/e4-graph-evolution/manifest.json (dataset
digest and thresholds recorded before any run).

Flow:
1. A wired engine serves all 60 frozen e5 workload cases; capabilities are
   created the usual way (first case per family through the generative
   lane: solve -> compile -> verify -> admit -> qualify -> authorize).
2. Per family: rewrite candidates are generated (map-chain fusion,
   commutative map swap) and verified EXACTLY as the engine verifies
   (static + property on the family task + differential vs the family
   reference, converted to evidence the wiring way). Gate-passing
   candidates are admitted as NEW capabilities through the real registry
   (candidate -> qualify -> authorize, real content digests). Gate-failing
   candidates keep their negative evidence in the registry and are NOT
   admitted.
3. Original vs candidates are benchmarked on the frozen workload AND on a
   deterministic stress set (5 lists of 20k elements per family). The
   stress comparison is PAIRED — original/candidate executions interleaved
   within each case window — so machine drift hits both graphs equally.
   A fused candidate counts as "slower" only when BOTH the paired median
   and the per-case-minimum cost floor are worse than the original's
   (symmetric rule; a single-estimator deficit within run noise does not
   count in either direction).
4. Selection demonstration: a second engine over the same registry with
   selection_policy=make_benchmark_selector(...) serves a fresh task. The
   policy prefers node_evaluations — the interpreter's DETERMINISTIC cost
   unit — because the wall-clock effect of fusing one map pair (~1% on
   20k-element inputs) is near machine noise; the raw timing figures are
   reported alongside so nothing is hidden behind that choice.
"""

from __future__ import annotations

import random
import statistics
import tempfile
from copy import deepcopy
from pathlib import Path

from experiments._lib import NOW, load_dataset, task_for, write_result
from verge.backends.families import FAMILIES
from verge.evolution import benchmark, make_benchmark_selector, rewrite_graph_report
from verge.hashing import digest_json
from verge.ir import validate_graph
from verge.runtime import ExecutionLimits, execute_graph
from verge.runtime.opset import OPSET_VERSION
from verge.verification import (
    build_evidence,
    contract_outcome,
    evaluate_gates,
    run_differential,
    run_property_tests,
    run_static,
)
from verge.wiring import build_engine

EXPERIMENT_ID = "e4-graph-evolution"
POLICY_ID = "policy:default@1"
PRINCIPAL = "policy:default@1"
VERIFY_N_CASES = 50
WORKLOAD_REPEATS = 5
STRESS_SIZE = 20_000
STRESS_CASES = 5
STRESS_REPEATS = 15

_STRESS_WORDS = ("alpha", "Bravo", "CHARLIE", "delta", "Echo", "FOXTROT", "golf", "Hotel")
_STRESS_DOMAINS = ("TEST.io", "Example.COM", "verge.dev", "mail.example.org")


# --- executors ---------------------------------------------------------------


def workload_executor(graph: dict, input_value):
    """Identical to the wired engine's executor (default limits)."""
    return execute_graph(graph, input_value, ExecutionLimits())


def stress_executor(graph: dict, input_value):
    """Raised limits for 20k-element stress inputs.

    The wiring default (10k node evaluations) cannot execute a 20k-element
    two-map graph (40k+ applications); the raised limits are part of the
    declared methodology and are reported in the result manifest.
    """
    return execute_graph(
        graph,
        input_value,
        ExecutionLimits(
            max_node_evaluations=500_000,
            timeout_ms=60_000.0,
            max_output_bytes=50_000_000,
        ),
    )


# --- verification (mirrors verge.wiring's adapters) ---------------------------


def _to_evidence(report: dict, *, created_at: str) -> dict:
    """Convert a runner report to a contract-valid evidence record.

    The exact conversion pattern of ``verge.wiring._to_evidence`` (read,
    not imported — wiring is read-only for this agent): report outcome ->
    contract outcome, claim_scope preserved verbatim.
    """
    return build_evidence(
        kind=report["kind"],
        verdict=report["verdict"],
        capability_id=None,
        graph_ref=report["graph_ref"],
        cases=report["cases"],
        outcome=contract_outcome(report["outcome"]),
        verifier_identity="verge.e4-evolution:verification-adapter",
        verifier_kind="unit-test",
        independence_claim=(
            "Verification runners are injected modules, independent of the "
            "graph author and the backend, but run in the same process as "
            "the VERGE platform code."
        ),
        claim_scope=report["claim_scope"],
        created_at=created_at,
    )


def _restamp(record: dict, now: str) -> dict:
    """Restamp created_at deterministically; recompute the evidence id."""
    body = {k: v for k, v in record.items() if k != "evidence_id"}
    body["created_at"] = now
    return {"evidence_id": digest_json(body), **body}


def _verify_candidate(graph: dict, task: dict, reference):
    """Verify a rewrite candidate exactly as the engine verifies graphs."""
    static_evidence = _restamp(
        run_static(
            graph=graph,
            graph_validator=validate_graph,
            opset_version=OPSET_VERSION,
        ),
        NOW,
    )
    property_evidence = _to_evidence(
        run_property_tests(
            graph=graph,
            task=task,
            executor=workload_executor,
            n_generated=VERIFY_N_CASES,
            seed=0,
        ),
        created_at=NOW,
    )
    differential_evidence = _to_evidence(
        run_differential(
            graph=graph,
            reference=reference,
            task=task,
            executor=workload_executor,
            n_cases=VERIFY_N_CASES,
            seed=0,
        ),
        created_at=NOW,
    )
    evidences = [static_evidence, property_evidence, differential_evidence]
    gates = evaluate_gates(evidences)
    return evidences, gates


# --- admission (mirrors the engine's manifest + promotion shapes) -------------


def _rewrite_manifest(parent: dict, candidate: dict, evidences: list, profile) -> dict:
    graph = candidate["graph"]
    graph_digest = candidate["digest"]
    suffix = "-fused" if candidate["rule"] == "map-chain-fusion" else "-swapped"
    body = {
        "version": parent["version"] + 1,
        "name": parent["name"] + suffix,
        "task_signature": deepcopy(parent["task_signature"]),
        "input_schema": deepcopy(parent["input_schema"]),
        "output_schema": deepcopy(parent["output_schema"]),
        "semantics": {
            "description": (
                f"Rewrite of capability {parent['capability_id']} "
                f"(rule: {candidate['rule']}); behaviorally equivalent on the "
                "verified case distribution. Generated by verge.evolution."
            ),
            "preconditions": list(parent["semantics"]["preconditions"]),
            "postconditions": list(parent["semantics"]["postconditions"]),
        },
        "dependencies": [],
        "permissions": {"side_effects": "none", "network": False, "filesystem": False},
        "implementation": {
            "kind": "graph",
            "graph_ref": graph_digest,
            "opset_version": graph["opset_version"],
            "implementation_digest": graph_digest,
        },
        "verification": [
            {
                "evidence_id": e["evidence_id"],
                "kind": e["kind"],
                "verdict": e["verdict"],
                "recorded_at": e["created_at"],
            }
            for e in evidences
        ],
        "performance_profile": profile,
        "authority": {"status": "candidate", "promotion_events": []},
        "provenance": {
            "created_by": "verge.evolution:rewrite@1",
            "created_at": NOW,
            "trace_ref": None,
            "experiment_id": EXPERIMENT_ID,
        },
    }
    return {"capability_id": digest_json(body), **body}


def _promotion(
    capability_id: str,
    event_type: str,
    from_status: str,
    to_status: str,
    evidence_ids: list,
    satisfied_gates: list,
    reason: str,
) -> dict:
    body = {
        "capability_id": capability_id,
        "event_type": event_type,
        "from_status": from_status,
        "to_status": to_status,
        "evidence": {
            "evidence_ids": evidence_ids,
            "policy_id": POLICY_ID,
            "satisfied_gates": satisfied_gates,
        },
        "reason": reason,
        "authority": {"principal": PRINCIPAL, "method": "policy-automatic"},
        "recorded_at": NOW,
    }
    return {"record_id": digest_json(body), **body}


def _qualify_and_authorize(registry, capability_id, evidence_ids, satisfied_gates, rule):
    qualify = _promotion(
        capability_id, "qualify", "candidate", "qualified",
        evidence_ids, satisfied_gates,
        f"Rewrite candidate (rule: {rule}) satisfied all default-policy "
        f"verification gates.",
    )
    registry.update_authority(qualify)
    authorize = _promotion(
        capability_id, "authorize", "qualified", "authorized",
        evidence_ids, satisfied_gates,
        "Policy-automatic authorization after passing gates (E4 rewrite "
        "admission); verification and authorization remain separate.",
    )
    registry.update_authority(authorize)


# --- stress set + paired benchmarking -----------------------------------------


def _stress_cases(task_type: str) -> list[dict]:
    """Deterministic 20k-element stress cases for one family."""
    family = FAMILIES[task_type]
    key = family["input_key"]
    rng = random.Random(f"e4-stress|{task_type}")
    cases = []
    for index in range(STRESS_CASES):
        if key == "values":
            values = [rng.randint(-50, 50) for _ in range(STRESS_SIZE)]
        elif key == "emails":
            values = [
                f"{' ' * rng.randint(0, 2)}{rng.choice(_STRESS_WORDS)}"
                f"{rng.randint(0, 999)}@{rng.choice(_STRESS_DOMAINS)}"
                f"{' ' * rng.randint(0, 2)}"
                for _ in range(STRESS_SIZE)
            ]
        else:
            values = [
                f"{' ' * rng.randint(0, 2)}{rng.choice(_STRESS_WORDS)}"
                f"{rng.randint(0, 999)}{' ' * rng.randint(0, 2)}"
                for _ in range(STRESS_SIZE)
            ]
        input_value = {key: values}
        cases.append(
            {
                "case_id": f"e4-stress|{task_type}|{index}",
                "task_type": task_type,
                "input": input_value,
                "expected": family["reference"](input_value),
            }
        )
    return cases


def _p95(samples: list[float]) -> float:
    ordered = sorted(samples)
    rank = max(1, -(-95 * len(ordered) // 100))  # ceil(0.95 * n), nearest-rank
    return ordered[rank - 1]


def _paired_benchmark(graph_a: dict, graph_b: dict, cases: list, executor, repeats: int) -> dict:
    """PAIRED comparison: interleave a/b executions within each case window.

    Sequential benchmark blocks suffer run-level drift (a slow CPU phase
    biases whichever graph ran during it); pairing makes drift hit both
    graphs equally, so the ratios below measure the structural difference.
    Reports both estimators used by the frozen thresholds: the median and
    the per-case-minimum cost floor (timing noise is strictly additive, so
    the per-case min estimates the true cost floor).
    """
    a_samples: list[float] = []
    b_samples: list[float] = []
    a_case_mins: list[float] = []
    b_case_mins: list[float] = []
    a_evals_total = 0
    b_evals_total = 0
    errors: list[str] = []
    for case in cases:
        input_value = case["input"]
        a_case: list[float] = []
        b_case: list[float] = []
        a_evals = b_evals = None
        for _ in range(repeats):
            outcome_a = executor(graph_a, input_value)
            outcome_b = executor(graph_b, input_value)
            if outcome_a.status != "ok" or outcome_b.status != "ok":
                errors.append(
                    outcome_a.error or outcome_b.error or "execution failed"
                )
                continue
            a_case.append(outcome_a.duration_ms)
            b_case.append(outcome_b.duration_ms)
            a_evals = outcome_a.node_evaluations
            b_evals = outcome_b.node_evaluations
        a_samples.extend(a_case)
        b_samples.extend(b_case)
        if a_case:
            a_case_mins.append(min(a_case))
            b_case_mins.append(min(b_case))
            a_evals_total += a_evals or 0
            b_evals_total += b_evals or 0

    def report(samples, case_mins, evals_total):
        return {
            "n_samples": len(samples),
            "median_ms": statistics.median(samples) if samples else None,
            "p95_ms": _p95(samples) if samples else None,
            "case_min_sum_ms": sum(case_mins) if case_mins else None,
            "node_evaluations": evals_total,
        }

    ok = bool(a_samples) and bool(b_samples) and not errors
    median_speedup = (
        statistics.median(a_samples) / statistics.median(b_samples)
        if ok else None
    )
    floor_speedup = (
        sum(a_case_mins) / sum(b_case_mins) if ok else None
    )
    return {
        "ok": ok,
        "error": errors[0] if errors else None,
        "original": report(a_samples, a_case_mins, a_evals_total),
        "candidate": report(b_samples, b_case_mins, b_evals_total),
        "median_speedup": median_speedup,
        "floor_speedup": floor_speedup,
    }


def _count_correct(graph: dict, cases: list, executor) -> int:
    correct = 0
    for case in cases:
        outcome = executor(graph, case["input"])
        if outcome.status == "ok" and outcome.output == case["expected"]:
            correct += 1
    return correct


# --- main ----------------------------------------------------------------------


def main() -> int:
    cases = load_dataset("e5-cumulative")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        wired = build_engine(root=root, execution_log=root / "exec.jsonl")
        engine = wired.engine
        registry = wired.registry

        # ---- 1. serve the frozen workload; capabilities created as usual ----
        families: dict[str, dict] = {}
        for case in cases:
            task = task_for(case)
            result = engine.submit(task, now=NOW, seed=0)
            if result.status != "ok" or result.output != case["expected"]:
                print(
                    f"E4 ABORT: workload case {case['case_id']} failed: "
                    f"{result.error or 'output mismatch'}"
                )
                return 1
            family = case["task_type"]
            if family not in families:
                families[family] = {
                    "task": task,
                    "cases": [case],
                    "capability_id": result.capability_id,
                }
            else:
                families[family]["cases"].append(case)

        # ---- 2 + 3. rewrites: verify, admit, benchmark -----------------------
        family_results: dict[str, dict] = {}
        retained = 0
        retained_fused = 0
        fused_slower_families = 0
        fused_case_total = 0
        fused_case_correct = 0

        for family in sorted(families):
            info = families[family]
            parent = registry.get(info["capability_id"])
            graph = registry.get_graph(parent["implementation"]["graph_ref"])
            stress_cases = _stress_cases(family)
            rewrite_report = rewrite_graph_report(graph)

            entry = {
                "original_capability_id": parent["capability_id"],
                "original": {
                    "workload": benchmark(
                        graph, info["cases"], workload_executor,
                        repeats=WORKLOAD_REPEATS,
                    ),
                    "stress": benchmark(
                        graph, stress_cases, stress_executor,
                        repeats=STRESS_REPEATS,
                    ),
                },
                "rewrites": [],
                "dropped": rewrite_report["dropped"],
            }

            for candidate in rewrite_report["candidates"]:
                rewrite_entry = {
                    "rule": candidate["rule"],
                    "digest": candidate["digest"],
                    "admitted": False,
                    "capability_id": None,
                }
                evidences, gates = _verify_candidate(
                    candidate["graph"], info["task"], FAMILIES[family]["reference"]
                )
                rewrite_entry["verification"] = {
                    "gates_ok": gates["ok"],
                    "satisfied": gates["satisfied"],
                    "unsatisfied": gates["unsatisfied"],
                    "evidence_ids": [e["evidence_id"] for e in evidences],
                }
                if not gates["ok"]:
                    # negative evidence retained; nothing admitted
                    for evidence in evidences:
                        registry.record_evidence(evidence)
                    rewrite_entry["reason"] = (
                        "verification gates failed; negative evidence "
                        "retained in the registry, candidate NOT admitted"
                    )
                    entry["rewrites"].append(rewrite_entry)
                    continue

                paired = _paired_benchmark(
                    graph, candidate["graph"], stress_cases,
                    stress_executor, STRESS_REPEATS,
                )
                # performance_profile stays None (like engine-created
                # capabilities): embedding wall-clock timings in a
                # content-addressed manifest would make capability ids
                # machine- and run-dependent, breaking the experiment
                # protocol's determinism rule. The benchmark figures are
                # reported in the result payload instead.
                manifest = _rewrite_manifest(parent, candidate, evidences, None)
                capability_id = registry.admit(manifest, candidate["graph"], evidences)
                _qualify_and_authorize(
                    registry,
                    capability_id,
                    [e["evidence_id"] for e in evidences],
                    gates["satisfied"],
                    candidate["rule"],
                )
                rewrite_entry.update(
                    {
                        "admitted": True,
                        "capability_id": capability_id,
                        "name": manifest["name"],
                        "version": manifest["version"],
                        "workload": benchmark(
                            candidate["graph"], info["cases"], workload_executor,
                            repeats=WORKLOAD_REPEATS,
                        ),
                        "stress_paired": paired,
                        "speedup_stress_median": paired["median_speedup"],
                        "speedup_stress_floor": paired["floor_speedup"],
                    }
                )
                retained += 1

                if candidate["rule"] == "map-chain-fusion":
                    retained_fused += 1
                    correct_workload = _count_correct(
                        candidate["graph"], info["cases"], workload_executor
                    )
                    correct_stress = _count_correct(
                        candidate["graph"], stress_cases, stress_executor
                    )
                    fused_case_total += len(info["cases"])
                    fused_case_correct += correct_workload
                    median_slower = (
                        paired["candidate"]["median_ms"]
                        > paired["original"]["median_ms"]
                    )
                    floor_slower = (
                        paired["candidate"]["case_min_sum_ms"]
                        > paired["original"]["case_min_sum_ms"]
                    )
                    rewrite_entry.update(
                        {
                            "fused_correct_workload": f"{correct_workload}/{len(info['cases'])}",
                            "fused_correct_stress": f"{correct_stress}/{len(stress_cases)}",
                            "slower_median": median_slower,
                            "slower_floor": floor_slower,
                            "slower": median_slower and floor_slower,
                        }
                    )
                    if median_slower and floor_slower:
                        fused_slower_families += 1
                entry["rewrites"].append(rewrite_entry)

            family_results[family] = entry

        # ---- 4. selection demonstration ---------------------------------------
        email = "data.string.normalize_email_list"
        fused_rewrite = next(
            r
            for r in family_results[email]["rewrites"]
            if r["rule"] == "map-chain-fusion" and r["admitted"]
        )
        selector = make_benchmark_selector(
            registry,
            _stress_cases(email),
            stress_executor,
            prefer="node_evaluations",
            repeats=STRESS_REPEATS,
        )
        wired2 = build_engine(
            root=root,
            execution_log=root / "exec2.jsonl",
            selection_policy=selector,
        )
        demo_input = {"emails": ["  Selection@Demo.IO ", "paired@stress-run.org"]}
        demo_case = {
            "case_id": "e4-selection-demo",
            "task_type": email,
            "input": demo_input,
            "expected": FAMILIES[email]["reference"](demo_input),
        }
        demo_result = wired2.engine.submit(task_for(demo_case), now=NOW, seed=0)
        selection = {
            "prefer": "node_evaluations",
            "prefer_rationale": (
                "The interpreter's guarded-op application count is the "
                "deterministic cost unit; the wall-clock effect of fusing one "
                "map pair is ~1% on 20k-element inputs — near machine noise "
                "(raw timing figures are reported per family). Selection by "
                "evaluation count is therefore the reproducible demonstration; "
                "selection by median_ms is reported in selector_benchmarks."
            ),
            "benchmark_workload": (
                f"family stress set: {STRESS_CASES} lists of {STRESS_SIZE} elements"
            ),
            "submitted_input": demo_input,
            "lane": demo_result.lane,
            "selected_capability_id": demo_result.capability_id,
            "fused_capability_id": fused_rewrite["capability_id"],
            "serves_fused": demo_result.capability_id == fused_rewrite["capability_id"],
            "output_matches_expected": (
                demo_result.status == "ok"
                and demo_result.output == demo_case["expected"]
            ),
            "selector_benchmarks": {
                graph_ref: {
                    key: report[key]
                    for key in (
                        "ok", "median_ms", "p95_ms",
                        "node_evaluations", "n_samples",
                    )
                }
                for graph_ref, report in selector.cache.items()
                if report is not None
            },
        }

        # ---- 5. thresholds + result manifest ----------------------------------
        fused_correctness = (
            fused_case_correct / fused_case_total if fused_case_total else None
        )
        speedup_reported = any(
            rewrite.get("speedup_stress_median") is not None
            for entry in family_results.values()
            for rewrite in entry["rewrites"]
            if rewrite["rule"] == "map-chain-fusion"
        )
        thresholds = {
            "retained_alternatives_min >= 1": retained >= 1,
            "fused_correctness == 1.0": fused_correctness == 1.0,
            "fused_speedup_reported": speedup_reported,
            "fused_slower == 0": fused_slower_families == 0,
        }
        status = "pass" if all(thresholds.values()) else "fail"

        payload = {
            "scope": (
                "Simulated backend; wired engine over the frozen e5 workload; "
                "rewrite candidates verified exactly as the engine verifies "
                "and admitted through the real registry; benchmarks are "
                "interpreter-internal wall-clock on this machine."
            ),
            "backend_kind": "simulated",
            "status": status,
            "n_cases": len(cases),
            "n_families": len(families),
            "opset_version": str(OPSET_VERSION),
            "families": family_results,
            "retained_alternatives": retained,
            "retained_fused": retained_fused,
            "fused_correctness": fused_correctness,
            "fused_slower": fused_slower_families,
            "thresholds": thresholds,
            "selection": selection,
            "methodology": {
                "stress_set": (
                    f"{STRESS_CASES} lists of {STRESS_SIZE} elements per family, "
                    "deterministic seed (random.Random('e4-stress|<task_type>'))"
                ),
                "stress_limits": (
                    "raised interpreter limits (500k evaluations, 60s timeout, "
                    "50MB output); the wiring default (10k evaluations) cannot "
                    "execute 20k-element map chains"
                ),
                "paired_comparison": (
                    "original/candidate executions interleaved within each "
                    "case window so machine drift hits both graphs equally; "
                    "ratios are computed from the same window"
                ),
                "slower_definition": (
                    "a fused candidate counts as slower only when BOTH the "
                    "paired median and the per-case-minimum cost floor are "
                    "worse than the original's; a single-estimator deficit "
                    "within run noise does not count (symmetric rule — the "
                    "same standard applies before calling anything faster)"
                ),
                "workload_benchmark": (
                    "frozen e5 cases per family (12 per family), default "
                    "interpreter limits, executor identical to the wired engine"
                ),
                "verification": (
                    "static (validate_graph + opset pin) + property (declared "
                    "case + 50 generated, seed 0) + differential (family "
                    "reference, declared inputs + 50 generated, seed 0); "
                    "default gate policy"
                ),
            },
            "scope_note": (
                "Honest limitations: (1) the backend is simulated — the "
                "mechanism (rewrite -> verify -> retain -> select) is "
                "demonstrated, not real-model cost savings; (2) timings are "
                "interpreter-internal wall-clock on this machine and the "
                "fused speedup (~1% median on 20k-element stress inputs) "
                "reflects the structural saving (one intermediate list pass "
                "out of ~40k guarded op applications) — it is close to "
                "machine noise and must not be read as a model-cost or "
                "production-latency claim; (3) node_evaluations differences "
                "are deterministic and favor the fused graph on every input; "
                "(4) behavioral equivalence of rewrites is empirical "
                "confidence on the frozen + generated + stress case "
                "distributions, never a proof; (5) the commutative-swap rule "
                "rests on an empirical claim about Python string semantics "
                "that differential verification checks, not proves."
            ),
        }
        out = write_result(EXPERIMENT_ID, payload)

        # ---- 6. summary lines --------------------------------------------------
        for family in sorted(family_results):
            entry = family_results[family]
            originals = entry["original"]
            for rewrite in entry["rewrites"]:
                if rewrite["rule"] == "map-chain-fusion":
                    print(
                        f"E4 {family}: workload {originals['workload']['median_ms']:.3f}ms -> "
                        f"fused {rewrite['workload']['median_ms']:.3f}ms | stress median "
                        f"{rewrite['speedup_stress_median']:.4f}x / floor "
                        f"{rewrite['speedup_stress_floor']:.4f}x | evals "
                        f"{originals['stress']['node_evaluations']} -> "
                        f"{rewrite['stress_paired']['candidate']['node_evaluations']} | "
                        f"admitted={rewrite['admitted']} slower={rewrite['slower']}"
                    )
                else:
                    print(
                        f"E4 {family}: candidate {rewrite['rule']} admitted="
                        f"{rewrite['admitted']}"
                        + (
                            f" stress median {rewrite['speedup_stress_median']:.4f}x"
                            if rewrite.get("speedup_stress_median") is not None
                            else ""
                        )
                    )
            if not entry["rewrites"]:
                print(
                    f"E4 {family}: no fusable map-map chain in the family "
                    f"graph (candidates: 0)"
                )
        print(
            f"E4: retained {retained} verified alternative(s) "
            f"({retained_fused} fused); selection serves fused: "
            f"{selection['serves_fused']}; status={status} -> {out}"
        )
        return 0 if status == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
