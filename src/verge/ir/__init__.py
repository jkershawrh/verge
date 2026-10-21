"""VERGE graph IR — validation, canonicalization, structural hashing.

Public API:
- ``validate_graph(graph, *, opset_signatures=None, input_schema=None) -> list[str]``
- ``topological_order(nodes) -> list[str]``
- ``canonicalize_graph(graph) -> dict``
- ``graph_digest(graph) -> str``
"""

from verge.ir.canonical import canonicalize_graph, graph_digest
from verge.ir.graph import topological_order, validate_graph

__all__ = ["canonicalize_graph", "graph_digest", "topological_order", "validate_graph"]
