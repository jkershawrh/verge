"""VERGE graph IR — validation, canonicalization, structural hashing.

Public API:
- ``validate_graph(graph, *, opset_signatures=None, input_schema=None) -> list[str]``
- ``topological_order(nodes) -> list[str]``
- ``canonicalize_graph(graph) -> dict``
- ``graph_digest(graph) -> str``
"""

from verge.ir.graph import topological_order, validate_graph

__all__ = ["topological_order", "validate_graph"]
