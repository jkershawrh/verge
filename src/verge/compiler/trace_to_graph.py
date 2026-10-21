"""Compile a VERGE solution trace (contract ``verge.trace``) into graph IR.

Conversion rules:
- The trace is first validated against the ``verge.trace`` contract (CDD
  boundary discipline: every boundary validates through a versioned
  contract).
- Each step becomes a node: ``step_id`` -> ``node_id``, ``op`` and ``inputs``
  carry over unchanged (``$<step_id>`` and ``input...`` refs keep working),
  ``output_binding`` carries over. Trace-only fields (``produces``, ``cost``,
  model metadata) have no graph meaning and are dropped.
- Normalization: an absent or empty ``config: {}`` on a step is omitted from
  the node, so backends that spell "no configuration" differently compile to
  the same canonical graph.
- The compiled graph declares ``ir_version="1.0.0"`` and an ``opset_version``
  (parameter, default ``"1.0.0"``) — the trace contract has no opset pin, so
  the caller supplies it.
- A trace without ``output_binding`` cannot compile: the graph contract
  requires a declared output, and inventing one would be dishonest.

Pipeline: contract-validate trace -> convert -> ``validate_graph`` (with the
caller's ``opset_signatures``, if any) -> ``canonicalize_graph``. Any errors
surface as ``ValueError`` carrying the full error list (``compile_trace``)
or as ``(None, errors)`` (``compile_trace_with_errors``).

Note: dead steps are validated but pruned by canonicalization — a trace with
unreferenced steps still compiles (the steps must themselves be sound), and
the resulting digest ignores them. Together with alpha-renaming and
deterministic ordering this is the E1 mechanism: two backends whose traces
differ only in naming, step order, dead steps or empty-config spelling
compile to the same digest, proving they produced the same capability.
"""

from __future__ import annotations

from copy import deepcopy

from verge.contracts import validation_errors
from verge.ir.canonical import canonicalize_graph
from verge.ir.graph import validate_graph

TRACE_CONTRACT_ID = "verge.trace"
IR_VERSION = "1.0.0"
DEFAULT_OPSET_VERSION = None  # None → use the runtime's current version


def compile_trace_with_errors(
    trace: dict,
    *,
    opset_signatures: dict[str, dict] | None = None,
    opset_version: str = DEFAULT_OPSET_VERSION,
) -> tuple[dict | None, list[str]]:
    """Non-raising compile: ``(canonical_graph, [])`` or ``(None, errors)``."""
    if opset_version is None:
        from verge.runtime.opset import OPSET_VERSION
        opset_version = str(OPSET_VERSION)
    contract_errors = validation_errors(trace, TRACE_CONTRACT_ID)
    if contract_errors:
        return None, [f"trace contract violation: {e}" for e in contract_errors]

    if "output_binding" not in trace:
        return None, [
            "trace has no output_binding: a compiled graph must declare its output"
        ]

    nodes = []
    for step in trace["steps"]:
        node = {
            "node_id": step["step_id"],
            "op": step["op"],
            "inputs": deepcopy(step["inputs"]),
        }
        config = step.get("config")
        if config:
            node["config"] = deepcopy(config)
        nodes.append(node)

    graph = {
        "ir_version": IR_VERSION,
        "opset_version": opset_version,
        "nodes": nodes,
        "output_binding": deepcopy(trace["output_binding"]),
    }

    errors = validate_graph(graph, opset_signatures=opset_signatures)
    if errors:
        return None, errors

    try:
        canonical = canonicalize_graph(graph)
    except ValueError as exc:
        return None, [f"canonicalization failed: {exc}"]
    return canonical, []


def compile_trace(
    trace: dict,
    *,
    opset_signatures: dict[str, dict] | None = None,
    opset_version: str = DEFAULT_OPSET_VERSION,
) -> dict:
    """Compile a trace to its canonical graph; raise ``ValueError`` on errors.

    The exception message carries the full error list.
    """
    if opset_version is None:
        from verge.runtime.opset import OPSET_VERSION
        opset_version = str(OPSET_VERSION)
    graph, errors = compile_trace_with_errors(
        trace,
        opset_signatures=opset_signatures,
        opset_version=opset_version,
    )
    if errors:
        raise ValueError(
            f"trace does not compile to a valid graph "
            f"({len(errors)} error(s)): " + "; ".join(errors)
        )
    return graph
