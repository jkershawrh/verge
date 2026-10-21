"""Canonicalization and structural hashing of VERGE graphs.

``canonicalize_graph`` produces the canonical form used for content-addressed
graph identity, and ``graph_digest`` is its digest
(``digest_json(canonicalize_graph(graph))``).

Canonicalization algorithm (normative):
1. **Prune** — nodes unreachable from ``output_binding`` (transitively,
   through node input refs) do not participate and are dropped.
2. **Order** — deterministic greedy canonical labeling: repeatedly choose
   among "ready" nodes (all ``$ref`` dependencies already placed) the minimum
   of the key ``(op, structural signature, original node_id)``. The
   structural signature is the canonical JSON of the node's ``op``/``config``
   /``inputs`` with every ``$ref`` rewritten to the canonical index of its
   already-placed dependency — naming-independent, so wiring decides the
   order, not spelling.
3. **Alpha-rename** — the chosen order becomes ``n0``, ``n1``, ... and every
   ref (node inputs and output_binding, recursively) is rewritten.
4. ``ir_version``/``opset_version`` are preserved; literals are preserved
   exactly (``1`` and ``1.0`` remain distinct, per verge.hashing).

The input graph is never mutated; a fully new graph is returned.

Honest limitations (do not paper over these):
- **No commutative folding.** ``add(x, y)`` and ``add(y, x)`` canonicalize
  differently. Digests assert structural identity (same ops, same literal
  values, same wiring), never semantic equivalence; reassociation and port
  commutation are future equality-saturation concerns.
- **Greedy labeling is incomplete for structural twins.** When two nodes are
  indistinguishable by ``(op, signature)`` yet referenced asymmetrically, a
  renaming that reverses their lexicographic order produces a different
  canonical form (the ``original node_id`` tie-break is naming-dependent).
  Digest equality is therefore *sound* — equal digests imply structural
  identity modulo naming, ordering and pruned dead nodes — but not
  *complete* for such twin configurations. Full canonical labeling
  (nauty-style individualization-refinement) is future work.
- Canonicalization assumes a structurally sound graph (use ``validate_graph``
  first): it raises ``ValueError`` for dangling refs and cycles rather than
  guessing.

Complexity is O(n^2) node scans with signature recomputation — prototype
graph sizes are the intended domain.
"""

from __future__ import annotations

from copy import deepcopy

from verge.hashing import canonical_json, digest_json
from verge.ir.graph import (
    _find_cycle,
    _iter_binding_refs,
    _is_wellformed_ref,
    _port_refs,
)


def _reachable_nodes(by_id: dict, binding) -> set:
    """Node ids transitively reachable from the output_binding.

    Raises ValueError for malformed or dangling refs — canonicalization is
    for graphs that already passed structural validation.
    """
    reachable: set = set()
    stack: list = []
    for ref in _iter_binding_refs(binding):
        if not _is_wellformed_ref(ref):
            raise ValueError(f"cannot canonicalize: malformed ref {ref!r} in output_binding")
        if ref.startswith("$"):
            target = ref[1:]
            if target not in by_id:
                raise ValueError(
                    f"cannot canonicalize: output_binding references undefined node '${target}'"
                )
            stack.append(target)
    while stack:
        nid = stack.pop()
        if nid in reachable:
            continue
        reachable.add(nid)
        for _port, ref in _port_refs(by_id[nid].get("inputs")):
            if not _is_wellformed_ref(ref):
                raise ValueError(f"cannot canonicalize: malformed ref {ref!r} in node '{nid}' inputs")
            if ref.startswith("$"):
                target = ref[1:]
                if target not in by_id:
                    raise ValueError(
                        f"cannot canonicalize: node '{nid}' references undefined node '${target}'"
                    )
                if target not in reachable:
                    stack.append(target)
    return reachable


def _order_key(node: dict, placed: dict) -> tuple:
    """(op, structural signature, original node_id) ordering key.

    The signature rewrites each ``$ref`` to the canonical index of its
    already-placed dependency, making it independent of original naming.
    """
    op = node.get("op", "")
    inputs = node.get("inputs")
    if not isinstance(inputs, dict):
        inputs = {}
    normalized = {}
    for port, value in inputs.items():
        if (
            isinstance(value, dict)
            and len(value) == 1
            and "ref" in value
            and isinstance(value["ref"], str)
            and value["ref"].startswith("$")
            and value["ref"][1:] in placed
        ):
            normalized[port] = {"$ref": placed[value["ref"][1:]]}
        else:
            normalized[port] = value
    signature = canonical_json(
        {"op": op, "config": node.get("config"), "inputs": normalized}
    )
    return (op, signature, node.get("node_id", ""))


def _rewrite_port_value(value, name_map: dict):
    if (
        isinstance(value, dict)
        and len(value) == 1
        and "ref" in value
        and isinstance(value["ref"], str)
        and value["ref"].startswith("$")
        and value["ref"][1:] in name_map
    ):
        return {"ref": "$" + name_map[value["ref"][1:]]}
    return deepcopy(value)


def _rewrite_binding(binding, name_map: dict):
    if isinstance(binding, dict):
        if len(binding) == 1 and "ref" in binding:
            return _rewrite_port_value(binding, name_map)
        return {key: _rewrite_binding(value, name_map) for key, value in binding.items()}
    if isinstance(binding, list):
        return [_rewrite_binding(item, name_map) for item in binding]
    return binding


def canonicalize_graph(graph: dict) -> dict:
    """Return the canonical form of ``graph`` as a new dict.

    Prunes unreachable nodes, orders deterministically (tie-break: op,
    structural signature, original node_id), alpha-renames to n0, n1, ... and
    rewrites all refs. Raises ValueError on structurally broken graphs
    (dangling refs, cycles, duplicate/missing node ids).
    """
    if not isinstance(graph, dict):
        raise ValueError("graph must be a dict")
    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        raise ValueError("graph 'nodes' must be a list")

    by_id: dict = {}
    node_order: list = []
    for index, node in enumerate(nodes):
        if not isinstance(node, dict):
            raise ValueError(f"node at index {index} is not an object")
        nid = node.get("node_id")
        if not isinstance(nid, str) or not nid:
            raise ValueError(f"node at index {index} has no node_id")
        if not isinstance(node.get("op"), str):
            raise ValueError(f"node '{nid}' has no valid op")
        if not isinstance(node.get("inputs"), dict):
            raise ValueError(f"node '{nid}' has no valid inputs object")
        if nid in by_id:
            raise ValueError(f"duplicate node_id: '{nid}'")
        by_id[nid] = node
        node_order.append(nid)

    reachable = _reachable_nodes(by_id, graph.get("output_binding"))
    remaining_set = set(nid for nid in node_order if nid in reachable)

    deps: dict = {}
    for nid in node_order:
        if nid not in remaining_set:
            continue
        targets = set()
        for _port, ref in _port_refs(by_id[nid].get("inputs")):
            if isinstance(ref, str) and ref.startswith("$") and ref[1:] in remaining_set:
                targets.add(ref[1:])
        deps[nid] = targets

    placed: dict = {}
    ordered: list = []
    remaining = [nid for nid in node_order if nid in remaining_set]
    while remaining:
        candidates = [nid for nid in remaining if deps[nid] <= placed.keys()]
        if not candidates:
            cycle = _find_cycle(
                remaining,
                {nid: sorted(deps[nid] & remaining_set) for nid in remaining},
            )
            detail = " -> ".join(cycle) if cycle else ", ".join(sorted(remaining))
            raise ValueError(f"cycle: {detail}")
        best = min(candidates, key=lambda nid: _order_key(by_id[nid], placed))
        placed[best] = len(ordered)
        ordered.append(best)
        remaining.remove(best)

    name_map = {old: f"n{position}" for position, old in enumerate(ordered)}

    new_nodes = []
    for old in ordered:
        node = by_id[old]
        new_node = {
            "node_id": name_map[old],
            "op": node["op"],
            "inputs": {
                port: _rewrite_port_value(value, name_map)
                for port, value in node["inputs"].items()
            },
        }
        if "config" in node:
            new_node["config"] = deepcopy(node["config"])
        new_nodes.append(new_node)

    return {
        "ir_version": graph.get("ir_version"),
        "opset_version": graph.get("opset_version"),
        "nodes": new_nodes,
        "output_binding": _rewrite_binding(graph.get("output_binding"), name_map),
    }


def graph_digest(graph: dict) -> str:
    """Content digest of a graph: SHA-256 over its canonical form."""
    return digest_json(canonicalize_graph(graph))
