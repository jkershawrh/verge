"""Sandboxed deterministic interpreter for VERGE computational graphs.

Executes an untrusted graph against the closed pure-op registry with three
resource limits: an op-application budget, a wall-clock timeout and an
output size guard.

Guarantees:

- ``execute_graph`` never raises for bad graphs or bad values — every
  failure becomes ``status='error'`` (or ``'timeout'``) with an error
  string, ``output=None``.
- Deterministic: node input ports are resolved in fixed signature order,
  the registry is a static table, and no randomness of any kind is used.
  ``time.monotonic`` is read only for the timeout check; it never appears
  in a computed output.
- Structural pre-validation (shape, ir/opset version, unknown op, unknown
  port, dangling reference, cycles) happens before any evaluation and
  always yields ``status='error'`` with zero node evaluations.
- The runtime executes every opset version it declares support for
  (opset v1.2.0 is additive over v1.1.0 and v1.0.0); a graph pinned to a
  version outside that set is rejected structurally. Feature floors keep
  the pin honest provenance, not decoration: chained ``list.map`` configs
  require a ``"1.1.0"``-or-newer pin, while chained ``list.filter``
  configs and the ``logic.case`` op require ``"1.2.0"`` (under the older
  runtimes those were evaluation-time errors, so the floors reject nothing
  that was previously legal). Floors are checked at top-level node configs
  and one level into chain entries; deeper nesting still fails
  evaluation-time config validation on any runtime that does not support
  it.
- Evaluation is lazy (driven by ``output_binding``) and memoized; a node
  referenced N times evaluates once. ``logic.select`` is EAGER: both input
  branches are resolved — and counted — before the op chooses one.
- Every op application counts against ``max_node_evaluations``, including
  each ``list.map``/``list.filter`` element application at every nesting
  depth and every chained-application position (the opset's evaluation
  choke point threads the limiter through).
- The wall clock is checked between applications; exceeding ``timeout_ms``
  yields ``status='timeout'``.
- The final result is guarded: its canonical JSON encoding must serialize
  and fit within ``max_output_bytes``.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any

from ..hashing import canonical_json
from . import opset
from .opset import OpError

_NODE_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_REF_RE = re.compile(r"^(input(\.[A-Za-z0-9_-]+)*|\$[a-z][a-z0-9_]*)$")
_INT_INDEX_RE = re.compile(r"^-?[0-9]+$")


@dataclass
class ExecutionLimits:
    """Resource limits for one graph execution."""

    max_node_evaluations: int = 10_000
    timeout_ms: float = 1000.0
    max_output_bytes: int = 1_000_000


@dataclass
class ExecutionOutcome:
    """Result of one graph execution."""

    status: str  # "ok" | "error" | "timeout"
    output: Any
    error: str | None
    node_evaluations: int
    duration_ms: float


class _BudgetExceeded(Exception):
    """Internal: op-application budget exhausted (maps to status 'error')."""


class _TimeoutExceeded(Exception):
    """Internal: wall-clock timeout (maps to status 'timeout')."""


class _Limiter:
    """Resource guard invoked before every op application."""

    __slots__ = ("_max_evaluations", "_timeout_ms", "_start", "count")

    def __init__(self, limits: ExecutionLimits, start: float) -> None:
        self._max_evaluations = limits.max_node_evaluations
        self._timeout_ms = limits.timeout_ms
        self._start = start
        self.count = 0

    def check(self) -> None:
        if self.count >= self._max_evaluations:
            raise _BudgetExceeded(
                f"node evaluation budget exceeded after {self.count} op "
                f"applications (limit {self._max_evaluations})"
            )
        elapsed_ms = (time.monotonic() - self._start) * 1000.0
        if elapsed_ms > self._timeout_ms:
            raise _TimeoutExceeded(
                f"execution timeout: exceeded wall-clock limit of {self._timeout_ms}ms"
            )
        self.count += 1


# --- structural pre-validation ----------------------------------------------


def _port_value_shape(pv: Any, where: str) -> str | None:
    """Validate a port value's shape; return its ref string if it is a ref."""
    if isinstance(pv, dict):
        keys = set(pv)
        if keys == {"ref"}:
            ref = pv["ref"]
            if not isinstance(ref, str) or not _REF_RE.fullmatch(ref):
                raise OpError("structural", f"invalid reference {ref!r} in {where}")
            return ref
        if keys == {"literal"}:
            return None
        raise OpError(
            "structural",
            f"{where}: port value must be {{'ref': ...}} or {{'literal': ...}} "
            f"or a JSON scalar, got object keys {sorted(keys)}",
        )
    if isinstance(pv, (str, int, float, bool)) or pv is None:
        return None
    raise OpError(
        "structural",
        f"{where}: port value must be a ref object, literal object, or JSON scalar",
    )


def _validate_binding(binding: Any, node_ids: set[str], where: str) -> None:
    """Recursively validate an output binding; check refs resolve to nodes."""
    if isinstance(binding, dict):
        if "ref" in binding:
            if set(binding) != {"ref"}:
                raise OpError(
                    "structural",
                    f"{where}: a ref binding must have exactly one 'ref' key",
                )
            _port_value_shape({"ref": binding["ref"]}, where)
            ref = binding["ref"]
            if ref.startswith("$") and ref[1:] not in node_ids:
                raise OpError("structural", f"dangling reference '{ref}' in {where}")
            return
        for key, value in binding.items():
            _validate_binding(value, node_ids, f"{where}.{key}")
        return
    if isinstance(binding, list):
        for idx, item in enumerate(binding):
            _validate_binding(item, node_ids, f"{where}[{idx}]")
        return
    if isinstance(binding, (str, int, float, bool)) or binding is None:
        return
    raise OpError("structural", f"{where}: invalid output binding value")


def _ensure_acyclic(node_ids: set[str], deps: dict[str, tuple[str, ...]]) -> None:
    """Iterative Kahn's algorithm; raises on any cycle (no recursion depth limit)."""
    indegree = {nid: 0 for nid in node_ids}
    dependents: dict[str, list[str]] = {nid: [] for nid in node_ids}
    for nid, node_deps in deps.items():
        seen: set[str] = set()
        for dep in node_deps:
            if dep in seen:
                continue
            seen.add(dep)
            indegree[nid] += 1
            dependents[dep].append(nid)
    ready = [nid for nid, degree in indegree.items() if degree == 0]
    processed = 0
    while ready:
        nid = ready.pop()
        processed += 1
        for dependent in dependents[nid]:
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                ready.append(dependent)
    if processed != len(node_ids):
        remaining = sorted(nid for nid, degree in indegree.items() if degree > 0)
        raise OpError(
            "structural",
            f"cycle detected involving nodes: {', '.join(remaining)}",
        )


def _alias_for(spec, canonical_port: str) -> str | None:
    """Reverse alias lookup: the accepted alias name for a canonical port."""
    for alias, canonical in spec.aliases.items():
        if canonical == canonical_port:
            return alias
    return None


def _version_tuple(version: Any) -> tuple[int, ...] | None:
    """Parse an ``x.y.z`` version string into a comparable tuple.

    Returns None for anything unparseable (the opset-support gate, which
    runs first, has already rejected unknown pins by then; None here just
    means "cannot floor-compare", deferring to that gate).
    """
    if not isinstance(version, str):
        return None
    parts = version.split(".")
    if not parts or not all(part.isdigit() for part in parts):
        return None
    return tuple(int(part) for part in parts)


def _feature_floor(op: Any, config: Any) -> tuple[str, str] | None:
    """(feature description, minimum opset version) for post-v1.0.0 features.

    None means the op/config combination is legal under every supported
    opset pin. The floors mirror what older runtimes rejected: chained
    ``list.map`` configs were a v1.1.0 feature; chained ``list.filter``
    configs and the ``logic.case`` op are v1.2.0 features.
    """
    if op == "logic.case":
        return ("op 'logic.case'", "1.2.0")
    if isinstance(config, dict) and "ops" in config:
        if op == "list.map":
            return ("chained list.map config", "1.1.0")
        if op == "list.filter":
            return ("chained list.filter config", "1.2.0")
    return None


def _validate_structure(graph: Any) -> tuple[dict[str, dict], dict[str, tuple[str, ...]]]:
    """Full structural validation; returns (node map, dependency edges)."""
    if not isinstance(graph, dict):
        raise OpError("structural", "graph must be a JSON object")
    for field in ("ir_version", "opset_version", "nodes", "output_binding"):
        if field not in graph:
            raise OpError("structural", f"graph is missing required field '{field}'")
    if graph["ir_version"] != "1.0.0":
        raise OpError(
            "structural",
            f"unsupported ir_version {graph['ir_version']!r} (expected '1.0.0')",
        )
    if graph["opset_version"] not in opset.SUPPORTED_OPSET_VERSIONS:
        raise OpError(
            "structural",
            f"opset version mismatch: graph pins {graph['opset_version']!r}, "
            f"runtime provides {opset.OPSET_VERSION!r} "
            f"(supports {' or '.join(opset.SUPPORTED_OPSET_VERSIONS)})",
        )
    nodes = graph["nodes"]
    if not isinstance(nodes, list):
        raise OpError("structural", "graph.nodes must be an array")
    # The pin is pre-validated against SUPPORTED_OPSET_VERSIONS above, so it
    # always parses; the None guard keeps the floor checks total anyway.
    pin = graph["opset_version"]
    pin_tuple = _version_tuple(pin)
    node_map: dict[str, dict] = {}
    for node in nodes:
        if not isinstance(node, dict):
            raise OpError("structural", "each node must be an object")
        nid = node.get("node_id")
        if not isinstance(nid, str) or not _NODE_ID_RE.fullmatch(nid):
            raise OpError("structural", f"invalid node_id {nid!r}")
        if nid in node_map:
            raise OpError("structural", f"duplicate node_id '{nid}'")
        op = node.get("op")
        if not isinstance(op, str) or op not in opset._REGISTRY:
            raise OpError("structural", f"unknown op {op!r} in node '{nid}'")
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            raise OpError("structural", f"node '{nid}': inputs must be an object")
        declared_ports = opset._REGISTRY[op].inputs
        aliases = opset._REGISTRY[op].aliases
        for port, value in inputs.items():
            if port not in declared_ports and port not in aliases:
                raise OpError(
                    "structural",
                    f"unknown port '{port}' for op '{op}' in node '{nid}'",
                )
            _port_value_shape(value, f"node '{nid}' port '{port}'")
        config = node.get("config", {})
        if not isinstance(config, dict):
            raise OpError("structural", f"node '{nid}': config must be an object")
        # Pin honesty (feature floors): reject nothing that was legal under
        # the pinned runtime, but refuse pins that predate a used feature.
        feature = _feature_floor(op, config)
        if feature is not None:
            description, minimum = feature
            if pin_tuple is not None and pin_tuple < _version_tuple(minimum):
                raise OpError(
                    "structural",
                    f"node '{nid}': {description} requires opset_version "
                    f"'{minimum}' (graph pins '{pin}')",
                )
        # One level into chain entries: an entry op that is itself a newer
        # feature (e.g. logic.case as a map-chain stage) must not run under
        # an older pin. Deeper nesting is evaluation-time validated.
        entries = config.get("ops")
        if isinstance(entries, list):
            for entry in entries:
                if isinstance(entry, str):
                    entry_op, entry_config = entry, None
                elif isinstance(entry, dict):
                    entry_op = entry.get("op")
                    entry_config = entry.get("config")
                else:
                    continue
                entry_feature = _feature_floor(entry_op, entry_config)
                if entry_feature is None:
                    continue
                entry_description, entry_minimum = entry_feature
                if pin_tuple is not None and pin_tuple < _version_tuple(entry_minimum):
                    raise OpError(
                        "structural",
                        f"node '{nid}': chain entry {entry_description} "
                        f"requires opset_version '{entry_minimum}' "
                        f"(graph pins '{pin}')",
                    )
        node_map[nid] = node

    deps: dict[str, tuple[str, ...]] = {}
    for nid, node in node_map.items():
        spec = opset._REGISTRY[node["op"]]
        node_inputs = node["inputs"]
        node_deps: list[str] = []
        # Signature port order (aliases as fallback) fixes the order in
        # which dependencies are evaluated — deterministic by construction.
        for port in spec.inputs:
            raw_port = port
            raw = node_inputs.get(port)
            if raw is None:
                alias = _alias_for(spec, port)
                if alias is not None:
                    raw_port = alias
                    raw = node_inputs.get(alias)
            if isinstance(raw, dict) and set(raw) == {"ref"} and raw["ref"].startswith("$"):
                target = raw["ref"][1:]
                if target not in node_map:
                    raise OpError(
                        "structural",
                        f"dangling reference '{raw['ref']}' in node '{nid}' port '{raw_port}'",
                    )
                node_deps.append(target)
        deps[nid] = tuple(node_deps)
    _validate_binding(graph["output_binding"], set(node_map), "output_binding")
    _ensure_acyclic(set(node_map), deps)
    return node_map, deps


# --- evaluation engine -------------------------------------------------------


class _Engine:
    """Lazy, memoized, iterative node evaluation."""

    def __init__(
        self,
        node_map: dict[str, dict],
        deps: dict[str, tuple[str, ...]],
        input_value: Any,
        limiter: _Limiter,
    ) -> None:
        self._nodes = node_map
        self._deps = deps
        self._input = input_value
        self._limiter = limiter
        self._memo: dict[str, Any] = {}

    def run(self, binding: Any) -> Any:
        return self._resolve_binding(binding)

    def _resolve_binding(self, binding: Any) -> Any:
        if isinstance(binding, dict):
            if "ref" in binding:
                return self._resolve_ref(binding["ref"])
            return {key: self._resolve_binding(value) for key, value in binding.items()}
        if isinstance(binding, list):
            return [self._resolve_binding(item) for item in binding]
        return binding

    def _resolve_ref(self, ref: str) -> Any:
        if ref.startswith("$"):
            return self._eval_node(ref[1:])
        if ref == "input":
            return self._input
        current = self._input
        for segment in ref.split(".")[1:]:
            current = self._walk(current, segment, ref)
        return current

    @staticmethod
    def _walk(current: Any, segment: str, ref: str) -> Any:
        if isinstance(current, dict):
            if segment in current:
                return current[segment]
            raise OpError("unresolved_ref", f"reference '{ref}': key '{segment}' not found")
        if isinstance(current, list):
            if not _INT_INDEX_RE.fullmatch(segment):
                raise OpError(
                    "unresolved_ref",
                    f"reference '{ref}': '{segment}' is not a valid list index",
                )
            index = int(segment)
            if -len(current) <= index < len(current):
                return current[index]
            raise OpError(
                "unresolved_ref",
                f"reference '{ref}': index {index} out of range for list of length {len(current)}",
            )
        raise OpError(
            "unresolved_ref",
            f"reference '{ref}': cannot descend into {type(current).__name__} at '{segment}'",
        )

    def _eval_node(self, root: str) -> Any:
        """Iterative post-order expansion (no recursion-depth limit).

        Safe against unbounded recursion because structural validation has
        already proven the dependency graph acyclic.
        """
        stack: list[tuple[str, bool]] = [(root, False)]
        while stack:
            nid, expanded = stack.pop()
            if nid in self._memo:
                continue
            if expanded:
                self._apply_node(nid)
            else:
                stack.append((nid, True))
                # Push reversed so dependencies pop in signature port order.
                for dep in reversed(self._deps[nid]):
                    if dep not in self._memo:
                        stack.append((dep, False))
        return self._memo[root]

    def _apply_node(self, nid: str) -> Any:
        node = self._nodes[nid]
        op = node["op"]
        config = node.get("config", {})
        spec = opset._REGISTRY[op]
        try:
            # Signature port order fixes resolution order deterministically.
            # Resolving ALL ports first makes logic.select eager by construction.
            node_inputs = node["inputs"]
            inputs = {}
            for port in spec.inputs:
                if port in node_inputs:
                    value = node_inputs[port]
                else:
                    alias = _alias_for(spec, port)
                    if alias is None or alias not in node_inputs:
                        continue
                    value = node_inputs[alias]
                if isinstance(value, dict):
                    if "ref" in value:
                        inputs[port] = self._resolve_ref(value["ref"])
                    else:
                        inputs[port] = value["literal"]
                else:
                    inputs[port] = value
            result = opset._evaluate(op, inputs, config, self._limiter.check)
        except OpError as exc:
            if exc.node is None:
                raise OpError(exc.kind, f"node '{nid}': {exc.message}", node=nid) from None
            raise
        self._memo[nid] = result
        return result


# --- public entry point ------------------------------------------------------


def execute_graph(
    graph: dict,
    input_value: Any,
    limits: ExecutionLimits | None = None,
) -> ExecutionOutcome:
    """Execute an untrusted graph in the sandbox; never raises."""
    effective_limits = limits if limits is not None else ExecutionLimits()
    start = time.monotonic()
    limiter = _Limiter(effective_limits, start)

    def outcome(status: str, output: Any, error: str | None) -> ExecutionOutcome:
        return ExecutionOutcome(
            status=status,
            output=output,
            error=error,
            node_evaluations=limiter.count,
            duration_ms=(time.monotonic() - start) * 1000.0,
        )

    try:
        node_map, deps = _validate_structure(graph)
        engine = _Engine(node_map, deps, input_value, limiter)
        output = engine.run(graph["output_binding"])
    except _TimeoutExceeded as exc:
        return outcome("timeout", None, str(exc))
    except _BudgetExceeded as exc:
        return outcome("error", None, str(exc))
    except OpError as exc:
        return outcome("error", None, str(exc))
    except Exception as exc:  # untrusted input must never crash the host
        return outcome("error", None, f"unexpected runtime failure: {type(exc).__name__}: {exc}")

    # Output size guard: canonical JSON must serialize and fit the budget.
    try:
        payload = canonical_json(output)
        size = len(payload.encode("utf-8"))
    except Exception as exc:
        return outcome("error", None, f"output serialization failed: {type(exc).__name__}: {exc}")
    if size > effective_limits.max_output_bytes:
        return outcome(
            "error",
            None,
            f"output too large: {size} bytes exceeds limit of {effective_limits.max_output_bytes} bytes",
        )
    return outcome("ok", output, None)
