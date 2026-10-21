"""Workload benchmarking for alternative execution graphs.

``benchmark`` measures one graph over a set of workload cases through an
injected executor (``verge.runtime.execute_graph`` in production). Raw
numbers are reported — no normalization, no seed control over timing; wall
clocks vary run to run and every consumer of these figures must say so.

Timing samples come from the executor's OWN ``duration_ms`` measurement
(``execute_graph`` measures from entry, including structural validation) —
the platform's native cost figure, not an outer stopwatch.

Honesty rules:
- samples are collected ONLY from executions that returned ``status=ok``;
  any failure makes ``ok`` False and records the first error;
- ``node_evaluations`` is deterministic: it is checked for determinism
  across repeats and reported as the sum over cases;
- an empty workload yields ``ok=False`` (timing nothing establishes
  nothing — mirroring the verification runners' zero-case rule).
"""

from __future__ import annotations

import math
import statistics
from typing import Any, Callable

__all__ = ["benchmark"]


def _case_input(case: Any) -> Any:
    """Workload cases are ``{"input": ...}`` dicts or bare input values."""
    if isinstance(case, dict) and "input" in case:
        return case["input"]
    return case


def _p95(samples: list[float]) -> float:
    """Nearest-rank 95th percentile (deterministic, no interpolation)."""
    ordered = sorted(samples)
    rank = max(1, math.ceil(0.95 * len(ordered)))
    return ordered[rank - 1]


def benchmark(
    graph: dict,
    cases: list,
    executor: Callable,
    repeats: int = 5,
) -> dict:
    """Benchmark one graph over ``cases``, ``repeats`` passes each.

    Returns a plain-dict report (JSON-serializable):

    - ``ok`` — True iff every execution returned status "ok";
    - ``n_cases`` / ``repeats`` / ``n_samples`` — what was actually run;
    - ``median_ms`` / ``p95_ms`` — over ALL (case, repeat) samples;
    - ``total_ms`` — sum over cases of each case's median (one workload
      pass, robust to per-case repeat noise);
    - ``node_evaluations`` — deterministic sum over cases (verified equal
      across repeats);
    - ``error`` — first failure reason, or None.
    """
    if not cases:
        return {
            "ok": False,
            "n_cases": 0,
            "repeats": repeats,
            "n_samples": 0,
            "median_ms": None,
            "p95_ms": None,
            "total_ms": None,
            "node_evaluations": 0,
            "error": "no cases: benchmarking nothing establishes nothing",
        }
    if repeats < 1:
        raise ValueError(f"repeats must be >= 1, got {repeats}")

    all_samples: list[float] = []
    per_case_medians: list[float] = []
    per_case_evals: list[int] = []
    errors: list[str] = []

    for case in cases:
        input_value = _case_input(case)
        case_samples: list[float] = []
        case_evals: int | None = None
        for _ in range(repeats):
            outcome = executor(graph, input_value)
            status = getattr(outcome, "status", None)
            if status != "ok":
                errors.append(
                    getattr(outcome, "error", None) or f"execution status={status}"
                )
                continue
            case_samples.append(float(getattr(outcome, "duration_ms", 0.0)))
            evaluations = int(getattr(outcome, "node_evaluations", 0))
            if case_evals is None:
                case_evals = evaluations
            elif case_evals != evaluations:
                errors.append(
                    f"nondeterministic node_evaluations for one case "
                    f"({case_evals} then {evaluations})"
                )
        if case_samples:
            all_samples.extend(case_samples)
            per_case_medians.append(statistics.median(case_samples))
        if case_evals is not None:
            per_case_evals.append(case_evals)

    ok = not errors
    return {
        "ok": ok,
        "n_cases": len(cases),
        "repeats": repeats,
        "n_samples": len(all_samples),
        "median_ms": statistics.median(all_samples) if all_samples else None,
        "p95_ms": _p95(all_samples) if all_samples else None,
        "total_ms": sum(per_case_medians) if per_case_medians else None,
        "node_evaluations": sum(per_case_evals),
        "error": errors[0] if errors else None,
    }
