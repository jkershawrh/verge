"""Rewrite engine: alternative execution graphs from canonical graphs.

E4's discovery side. ``rewrite_graph`` generates CANDIDATE alternatives; it
never verifies, admits or authorizes anything — that stays with the
engine/registry flow (discovery, verification, authorization and execution
are separate by AGENTS.md).

Rules
-----
- **map-chain-fusion** — consecutive nodes ``n_i`` (producer) and ``n_j``
  (consumer) where both are ``list.map`` with single-op configs, ``n_j``'s
  list port references ``$n_i``, and NOTHING else references ``$n_i``
  (no other node input, no output_binding slot), fuse into ONE ``list.map``
  node with config ``{"ops": [entry_i, entry_j]}`` — order preserved, data
  flows entry_i then entry_j. Applied repeatedly, so chains of 3+ maps
  collapse to a single node. The fused graph pins opset ``"1.1.0"`` (the
  chained config is a v1.1.0 feature).
- **commutative-map-swap** — adjacent single-op ``list.map`` pairs whose ops
  commute on strings (``trim∘to_lower == to_lower∘trim``; the commuting set
  is declared below and is an empirical claim about Python ``str``
  semantics, verified downstream by property/differential testing — never
  assumed as proof) swap order. This yields a different structural digest
  with identical behavior, and keeps the graph's original opset pin (no new
  features are used).
- **identity-node insertion is FORBIDDEN** — the canonicalizer prunes
  no-ops, so such "rewrites" would be dead weight; they are never
  generated.

Every candidate is canonicalized and validated before it leaves this
module; invalid candidates are dropped with the reason recorded in
``rewrite_graph_report``'s ``dropped`` list (negative evidence, retained).

Validation design (honest limitation): ``verge.ir.validate_graph`` with
``opset_signatures`` knows the v1.0.0 higher-order config forms only — its
config checker rejects the chained form. Because ``ir/graph.py`` is outside
this package's ownership, chain-form candidates are validated at the
signature level through their **expansion**: ``_expand_chains`` rewrites
the chained configs back into the equivalent sequential single-op maps
(the exact inverse of fusion), which then goes through
``validate_graph`` WITH the runtime opset signatures. A chain-form
candidate is signature-valid iff its expansion is.
"""

from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
from typing import Any

from verge.hashing import digest_json
from verge.ir.canonical import canonicalize_graph
from verge.ir.graph import _iter_binding_refs, validate_graph
from verge.runtime import list_ops, op_signature

RULE_FUSION = "map-chain-fusion"
RULE_SWAP = "commutative-map-swap"

#: The opset pin fused graphs must carry: the chained list.map config is a
#: v1.1.0 feature (mission-frozen constant, not derived from the runtime).
FUSED_OPSET_VERSION = "1.1.0"

#: Unordered op pairs that commute on Python strings. Empirical claim
#: (true for str.trim/str.lower/str.upper composition on all inputs we know
#: of); every swap candidate is still gated by property + differential
#: verification before it can be retained.
_COMMUTING_STRING_OP_PAIRS = frozenset(
    {
        frozenset(("string.trim", "string.to_lower")),
        frozenset(("string.trim", "string.to_upper")),
    }
)


@lru_cache(maxsize=1)
def _runtime_signatures() -> dict[str, dict]:
    return {op: op_signature(op) for op in list_ops()}


# ---------------------------------------------------------------------------
# graph introspection helpers
# ---------------------------------------------------------------------------


def _list_port_ref(node: dict) -> str | None:
    """The producer node id referenced by a list op's list port, if any.

    Accepts both the canonical ``l`` port and the v1.0.0 ``list`` alias.
    """
    inputs = node.get("inputs")
    if not isinstance(inputs, dict):
        return None
    port_value = inputs.get("l", inputs.get("list"))
    if (
        isinstance(port_value, dict)
        and isinstance(port_value.get("ref"), str)
        and port_value["ref"].startswith("$")
    ):
        return port_value["ref"][1:]
    return None


def _ref_counts(graph: dict) -> dict[str, int]:
    """How often each node id is referenced (node inputs + output binding)."""
    counts: dict[str, int] = {}
    for node in graph["nodes"]:
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for port_value in inputs.values():
            if (
                isinstance(port_value, dict)
                and isinstance(port_value.get("ref"), str)
                and port_value["ref"].startswith("$")
            ):
                target = port_value["ref"][1:]
                counts[target] = counts.get(target, 0) + 1
    for ref in _iter_binding_refs(graph.get("output_binding")):
        if isinstance(ref, str) and ref.startswith("$"):
            counts[ref[1:]] = counts.get(ref[1:], 0) + 1
    return counts


def _single_op_entry(config: Any) -> dict | str | None:
    """The chain entry for a v1.0.0 single-op higher-order config, or None.

    ``{"op": <name>}`` -> bare name; ``{"op": <name>, "config": {...}}`` ->
    the entry object. Anything else (chain form, malformed) -> None.
    """
    if not isinstance(config, dict):
        return None
    keys = set(config)
    if keys == {"op"} and isinstance(config["op"], str):
        return config["op"]
    if (
        keys == {"op", "config"}
        and isinstance(config["op"], str)
        and isinstance(config["config"], dict)
    ):
        return {"op": config["op"], "config": config["config"]}
    return None


def _fusable_entries(config: Any) -> list | None:
    """The ordered chain entries of a single-op OR chain-form map config."""
    if not isinstance(config, dict):
        return None
    if set(config) == {"ops"}:
        entries = config["ops"]
        if not isinstance(entries, list) or not entries:
            return None
        return list(entries)
    entry = _single_op_entry(config)
    if entry is None:
        return None
    return [entry]


def _entry_to_config(entry: dict | str) -> dict:
    """The single-op node config equivalent to one chain entry."""
    if isinstance(entry, str):
        return {"op": entry}
    config: dict = {"op": entry["op"]}
    if "config" in entry:
        config["config"] = entry["config"]
    return config


def _entry_op_name(entry: dict | str) -> str | None:
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict) and isinstance(entry.get("op"), str):
        return entry["op"]
    return None


# ---------------------------------------------------------------------------
# rule (a): map-chain fusion
# ---------------------------------------------------------------------------


def _fuse_once(graph: dict) -> tuple[dict | None, str | None]:
    """One leftmost fusion pass; returns (fused graph, description) or (None, None).

    Deterministic: nodes are scanned in list order (canonical graphs have a
    deterministic order), and each pass fuses the first eligible pair.
    """
    nodes = graph["nodes"]
    by_id = {node["node_id"]: node for node in nodes}
    counts = _ref_counts(graph)
    for node in nodes:
        if node.get("op") != "list.map":
            continue
        producer_id = _list_port_ref(node)
        if producer_id is None or producer_id == node["node_id"]:
            continue
        producer = by_id.get(producer_id)
        if producer is None or producer.get("op") != "list.map":
            continue
        entries_j = _fusable_entries(node.get("config", {}))
        entries_i = _fusable_entries(producer.get("config", {}))
        if entries_i is None or entries_j is None:
            continue
        if counts.get(producer_id, 0) != 1:
            continue  # the producer's value is needed elsewhere: keep both
        # The fused node inherits the CONSUMER's port names but its list
        # port must be rewired to the PRODUCER's list port (the value that
        # fed the chain's first op) — the producer node disappears.
        producer_inputs = producer.get("inputs", {})
        producer_list_port = producer_inputs.get(
            "l", producer_inputs.get("list")
        )
        new_inputs = deepcopy(node["inputs"])
        if "l" in new_inputs:
            new_inputs["l"] = deepcopy(producer_list_port)
        elif "list" in new_inputs:
            new_inputs["list"] = deepcopy(producer_list_port)
        new_nodes = []
        for candidate_node in nodes:
            if candidate_node["node_id"] == producer_id:
                continue  # absorbed into the consumer
            if candidate_node["node_id"] == node["node_id"]:
                new_nodes.append(
                    {
                        "node_id": node["node_id"],
                        "op": "list.map",
                        "inputs": new_inputs,
                        "config": {"ops": list(entries_i) + list(entries_j)},
                    }
                )
            else:
                new_nodes.append(deepcopy(candidate_node))
        fused = {
            "ir_version": graph.get("ir_version"),
            "opset_version": FUSED_OPSET_VERSION,
            "nodes": new_nodes,
            "output_binding": deepcopy(graph["output_binding"]),
        }
        return fused, f"fused '{producer_id}' into '{node['node_id']}'"
    return None, None


# ---------------------------------------------------------------------------
# rule (b): commutative map swap
# ---------------------------------------------------------------------------


def _swap_candidates(graph: dict) -> list[dict]:
    """One swapped graph per adjacent commuting single-op map pair."""
    swapped_graphs: list[dict] = []
    nodes = graph["nodes"]
    by_id = {node["node_id"]: node for node in nodes}
    for node in nodes:
        if node.get("op") != "list.map":
            continue
        producer_id = _list_port_ref(node)
        if producer_id is None or producer_id == node["node_id"]:
            continue
        producer = by_id.get(producer_id)
        if producer is None or producer.get("op") != "list.map":
            continue
        entry_i = _single_op_entry(producer.get("config", {}))
        entry_j = _single_op_entry(node.get("config", {}))
        if entry_i is None or entry_j is None:
            continue
        op_i = _entry_op_name(entry_i)
        op_j = _entry_op_name(entry_j)
        if op_i is None or op_j is None or op_i == op_j:
            continue
        if frozenset((op_i, op_j)) not in _COMMUTING_STRING_OP_PAIRS:
            continue
        new_nodes = []
        for candidate_node in nodes:
            if candidate_node["node_id"] == producer_id:
                copy_node = deepcopy(candidate_node)
                copy_node["config"] = _entry_to_config(entry_j)
            elif candidate_node["node_id"] == node["node_id"]:
                copy_node = deepcopy(candidate_node)
                copy_node["config"] = _entry_to_config(entry_i)
            else:
                copy_node = deepcopy(candidate_node)
            new_nodes.append(copy_node)
        swapped_graphs.append(
            {
                "ir_version": graph.get("ir_version"),
                # a swap uses no v1.1.0 features: the pin stays honest
                "opset_version": graph.get("opset_version"),
                "nodes": new_nodes,
                "output_binding": deepcopy(graph["output_binding"]),
            }
        )
    return swapped_graphs


# ---------------------------------------------------------------------------
# candidate validation (expansion = signature-faithful proxy)
# ---------------------------------------------------------------------------


def _expand_chains(graph: dict) -> dict:
    """Expand every chained list.map config into sequential single-op maps.

    The expansion is behaviorally identical by construction (the exact
    inverse of fusion) and uses only v1.0.0 config forms, so it can be run
    through ``validate_graph`` WITH opset signatures. Raises ``ValueError``
    for malformed chain configs/entries.
    """
    entries_by_id: dict[str, list] = {}
    for node in graph["nodes"]:
        if node.get("op") != "list.map":
            continue
        config = node.get("config", {})
        if isinstance(config, dict) and set(config) == {"ops"}:
            entries = config["ops"]
            if not isinstance(entries, list) or not entries:
                raise ValueError(
                    f"node '{node['node_id']}': chained config 'ops' must be "
                    f"a non-empty list"
                )
            entries_by_id[node["node_id"]] = entries

    def remap_ref(ref: str) -> str:
        if isinstance(ref, str) and ref.startswith("$"):
            target = ref[1:]
            if target in entries_by_id:
                return f"${target}_e{len(entries_by_id[target]) - 1}"
        return ref

    def remap_port(port_value: Any) -> Any:
        if isinstance(port_value, dict) and isinstance(port_value.get("ref"), str):
            return {"ref": remap_ref(port_value["ref"])}
        return deepcopy(port_value)

    def remap_binding(binding: Any) -> Any:
        if isinstance(binding, dict):
            if "ref" in binding and isinstance(binding["ref"], str):
                return {"ref": remap_ref(binding["ref"])}
            return {key: remap_binding(value) for key, value in binding.items()}
        if isinstance(binding, list):
            return [remap_binding(item) for item in binding]
        return binding

    new_nodes: list[dict] = []
    for node in graph["nodes"]:
        entries = entries_by_id.get(node["node_id"])
        if entries is None:
            expanded = {
                "node_id": node["node_id"],
                "op": node["op"],
                "inputs": {
                    port: remap_port(value)
                    for port, value in node["inputs"].items()
                },
            }
            if "config" in node:
                expanded["config"] = deepcopy(node["config"])
            new_nodes.append(expanded)
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            raise ValueError(f"node '{node['node_id']}': inputs must be an object")
        list_port = inputs.get("l", inputs.get("list"))
        if not isinstance(list_port, dict):
            raise ValueError(
                f"node '{node['node_id']}': chained map has no list input port"
            )
        previous = remap_port(list_port)
        for position, entry in enumerate(entries):
            node_id = f"{node['node_id']}_e{position}"
            if isinstance(entry, str):
                config: dict = {"op": entry}
            elif (
                isinstance(entry, dict)
                and isinstance(entry.get("op"), str)
                and set(entry) <= {"op", "config"}
                and "op" in entry
            ):
                config = {"op": entry["op"]}
                if "config" in entry:
                    config["config"] = deepcopy(entry["config"])
            else:
                raise ValueError(
                    f"node '{node['node_id']}': malformed chain entry at "
                    f"position {position}"
                )
            new_nodes.append(
                {
                    "node_id": node_id,
                    "op": "list.map",
                    "inputs": {"l": previous},
                    "config": config,
                }
            )
            previous = {"ref": f"${node_id}"}
    return {
        "ir_version": graph.get("ir_version"),
        "opset_version": graph.get("opset_version"),
        "nodes": new_nodes,
        "output_binding": remap_binding(graph["output_binding"]),
    }


def validate_candidate(graph: dict) -> list[str]:
    """Validate a rewrite candidate; empty list = valid.

    1. Structural + ``verge.graph`` contract validation via
       ``verge.ir.validate_graph``.
    2. Signature-level validation: chained configs are expanded to the
       equivalent single-op graph (fusion's exact inverse) and validated
       through ``verge.ir.validate_graph`` WITH the runtime opset
       signatures — see the module docstring for why the expansion is the
       signature-faithful proxy for chain-form graphs.
    """
    errors = list(validate_graph(graph))
    if errors:
        return errors
    try:
        expansion = _expand_chains(graph)
    except ValueError as exc:
        return [str(exc)]
    return list(validate_graph(expansion, opset_signatures=_runtime_signatures()))


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------


def rewrite_graph_report(graph: dict) -> dict:
    """Generate rewrite candidates from a canonical graph.

    Returns ``{"candidates": [...], "dropped": [...]}``. Each candidate is
    ``{"rule": str, "graph": dict, "digest": str}`` — canonical, validated,
    deterministic order (rule name, then digest). Each drop is
    ``{"rule": str, "reason": str}`` — negative evidence, retained by the
    caller. The input graph is never mutated.
    """
    input_errors = validate_graph(graph)
    if input_errors:
        return {
            "candidates": [],
            "dropped": [
                {"rule": "input-graph", "reason": "; ".join(input_errors[:3])}
            ],
        }

    raw: list[tuple[str, dict]] = []

    # rule (a): fusion to a fixpoint (chains of 3+ collapse to one node)
    current = deepcopy(graph)
    fused_any = False
    while True:
        fused, _description = _fuse_once(current)
        if fused is None:
            break
        current = fused
        fused_any = True
    if fused_any:
        raw.append((RULE_FUSION, current))

    # rule (b): commutative swaps, generated from the ORIGINAL graph
    for swapped in _swap_candidates(graph):
        raw.append((RULE_SWAP, swapped))

    candidates: list[dict] = []
    dropped: list[dict] = []
    seen: set[str] = set()
    try:
        seen.add(digest_json(canonicalize_graph(graph)))  # no-op rewrites are dropped
    except ValueError:
        pass
    for rule, candidate in raw:
        try:
            canonical = canonicalize_graph(candidate)
        except ValueError as exc:
            dropped.append(
                {"rule": rule, "reason": f"canonicalization failed: {exc}"}
            )
            continue
        digest = digest_json(canonical)
        if digest in seen:
            dropped.append(
                {"rule": rule, "reason": "duplicate of an existing graph digest"}
            )
            continue
        seen.add(digest)
        errors = validate_candidate(canonical)
        if errors:
            dropped.append({"rule": rule, "reason": "; ".join(errors[:3])})
            continue
        candidates.append({"rule": rule, "graph": canonical, "digest": digest})
    candidates.sort(key=lambda entry: (entry["rule"], entry["digest"]))
    return {"candidates": candidates, "dropped": dropped}


def rewrite_graph(graph: dict) -> list[dict]:
    """Validated canonical rewrite candidates (the graphs only)."""
    return [entry["graph"] for entry in rewrite_graph_report(graph)["candidates"]]
