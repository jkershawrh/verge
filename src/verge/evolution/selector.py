"""Benchmark-guided selection for the engine's ``selection_policy`` seam.

The engine's seam (``verge.engine.VergeEngine``) calls
``selection_policy(authorized_manifests) -> manifest`` — the closure only
receives MANIFESTS, never graphs, so the graph source must be captured
elsewhere. Two layers:

- :func:`benchmark_selection_policy` — the generic policy factory: it takes
  the workload cases, an executor, and an injected ``graph_for(manifest)``
  lookup, and returns the seam-compatible closure. It benchmarks each
  candidate's graph on FIRST USE, caches results by ``graph_ref`` (shared
  graphs are benchmarked once), and returns the manifest with the best
  ``prefer`` metric. Ties (including shared graphs) break to the LOWEST
  ``capability_id`` — deterministic. Graphs that cannot be fetched or fail
  to execute sort last; if nothing is executable the lowest capability_id
  is returned (the engine will then report the execution failure honestly).
- :func:`make_benchmark_selector` — the registry-closing factory used by
  experiments and wiring callers: ``make_benchmark_selector(registry,
  cases, executor)`` closes over ``registry.get_graph``.

Honesty: selection is TIMING-based. The benchmark medians are wall-clock
measurements on this machine at first-use time; near-equal candidates can
flip between runs. Only the tie-break is deterministic.
"""

from __future__ import annotations

from typing import Any, Callable

from .benchmark import benchmark

__all__ = ["benchmark_selection_policy", "make_benchmark_selector"]

#: Metrics a policy may prefer (keys of the benchmark report).
_METRICS = ("median_ms", "p95_ms", "total_ms", "node_evaluations")

_MISSING = float("inf")


def _metric(result: dict | None, prefer: str) -> float:
    """The selection key contribution of one benchmark result."""
    if not isinstance(result, dict) or not result.get("ok"):
        return _MISSING
    value = result.get(prefer)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return _MISSING
    return float(value)


def benchmark_selection_policy(
    cases: list,
    executor: Callable,
    *,
    prefer: str = "median_ms",
    repeats: int = 5,
    graph_for: Callable[[dict], dict | None],
) -> Callable[[list], dict]:
    """Build a seam-compatible selection policy over an injected graph lookup.

    Args:
        cases: workload cases (``{"input": ...}`` dicts or bare values) the
            candidates are benchmarked on — the workload defines "faster".
        executor: injected graph executor (``verge.runtime.execute_graph``
            shape; must return an object with status/output/error/
            duration_ms/node_evaluations).
        prefer: benchmark report key to minimize ("median_ms", "p95_ms",
            "total_ms", "node_evaluations").
        repeats: benchmark passes per case.
        graph_for: ``manifest -> graph | None`` — where graphs come from
            (the closure only receives manifests; see the module docstring).

    Returns:
        a closure ``(authorized_manifests) -> manifest``.
    """
    if prefer not in _METRICS:
        raise ValueError(
            f"prefer must be one of {', '.join(_METRICS)}, got {prefer!r}"
        )
    cache: dict[str, dict | None] = {}

    def policy(authorized_manifests: list) -> dict:
        if not authorized_manifests:
            raise ValueError(
                "selection policy called with no authorized manifests"
            )
        best: dict | None = None
        best_key: tuple[float, str] | None = None
        for manifest in sorted(
            authorized_manifests, key=lambda m: m["capability_id"]
        ):
            graph_ref = manifest["implementation"]["graph_ref"]
            if graph_ref not in cache:
                graph = graph_for(manifest)
                cache[graph_ref] = (
                    benchmark(graph, cases, executor, repeats=repeats)
                    if graph is not None
                    else None
                )
            key = (_metric(cache[graph_ref], prefer), manifest["capability_id"])
            if best_key is None or key < best_key:
                best_key = key
                best = manifest
        assert best is not None
        return best

    policy.cache = cache  # introspection: {graph_ref: benchmark report | None}
    policy.prefer = prefer
    return policy


def make_benchmark_selector(
    registry: Any,
    cases: list,
    executor: Callable,
    *,
    prefer: str = "median_ms",
    repeats: int = 5,
) -> Callable[[list], dict]:
    """Selection-policy factory closing over a capability registry.

    Each candidate manifest's graph is fetched via
    ``registry.get_graph(manifest["implementation"]["graph_ref"])``,
    benchmarked on first use (cached by graph_ref — shared graphs are
    benchmarked once) and the fastest manifest is returned; ties break to
    the lowest capability_id.
    """
    def graph_for(manifest: dict) -> dict | None:
        return registry.get_graph(manifest["implementation"]["graph_ref"])

    return benchmark_selection_policy(
        cases,
        executor,
        prefer=prefer,
        repeats=repeats,
        graph_for=graph_for,
    )
