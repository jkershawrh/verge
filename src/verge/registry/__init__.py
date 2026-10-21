"""Content-addressed capability registry (verge.registry).

The ledger is the source of truth for authority transitions; capability
manifests are rebuildable projections. See verge.registry.store and
verge.registry.search.
"""

from verge.registry.search import semantic_candidates
from verge.registry.store import CapabilityRegistry

__all__ = ["CapabilityRegistry", "semantic_candidates"]
