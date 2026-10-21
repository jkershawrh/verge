"""verge.evolution — recursive graph evolution (E4).

The E4 mechanism in three pieces, all DISCOVERY-side only:

- :mod:`verge.evolution.rewrite` — alternative execution graphs from
  canonical graphs (map-chain fusion, commutative map swap). Candidates are
  canonicalized and validated before leaving the module.
- :mod:`verge.evolution.benchmark` — workload benchmarking of graphs
  through an injected executor (median/p95 wall ms, deterministic
  node-evaluation counts).
- :mod:`verge.evolution.selector` — ``benchmark_selection_policy`` /
  ``make_benchmark_selector``: closures compatible with the engine's
  ``selection_policy`` seam (``(authorized_manifests) -> manifest``).

Nothing here verifies, admits or authorizes capabilities: a rewrite
candidate only becomes a retained alternative through the normal
verification → admission → qualification → authorization flow
(``verge.verification`` + ``verge.registry``). Benchmark-guided selection
is timing-based wall-clock comparison on the caller's workload; only the
tie-break (lowest capability_id) is deterministic.
"""

from .benchmark import benchmark
from .rewrite import rewrite_graph, rewrite_graph_report, validate_candidate
from .selector import benchmark_selection_policy, make_benchmark_selector

__all__ = [
    "benchmark",
    "rewrite_graph",
    "rewrite_graph_report",
    "validate_candidate",
    "benchmark_selection_policy",
    "make_benchmark_selector",
]
