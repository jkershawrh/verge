"""Sandboxed deterministic interpreter for VERGE computational graphs.

Executes an untrusted graph against the closed pure-op registry with
layered resource limits (R-18 hardening): an op-application budget, a
wall-clock timeout, per-value operand/result caps, a cumulative
allocation budget over memoized results, and an output size guard.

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
- Every op operand and result is capped per value (``max_int_bits``,
  ``max_string_bytes``, ``max_list_len``; shallow checks at the choke
  point — operands before application, results immediately after). A
  violation is a typed ``OpError(kind='resource_limit')`` surfaced as
  ``status='error'``, exactly like budget exhaustion. Caps only reject
  executions; they never change the value of an admitted one.
- Every memoized node result is accounted once against the cumulative
  allocation budget ``max_total_output_bytes`` (approximate deep size,
  cheap to compute); exceeding it fails with the same typed error. This
  is what stops a graph of many legal-size intermediates from exhausting
  memory cumulatively behind a small final output.
- The wall clock is checked between applications; exceeding ``timeout_ms``
  yields ``status='timeout'``. KNOWN RESIDUAL: a single op application on
  legal-size operands can still run longer than ``timeout_ms`` inside
  that application — true intra-op interruption is not available in an
  in-process Python interpreter. The per-value operand caps are the
  designed mitigation: they bound operands to sizes at which no registry
  op's work factor grows unboundedly (the measured 8.26 s single
  ``number.multiply`` needed ~16.6M-bit operands, which the 20_000-bit
  cap rejects before the application starts).
- The final result is guarded: its canonical JSON encoding must serialize
  and fit within ``max_output_bytes``.
"""

from __future__ import annotations

import math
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
    """Resource limits for one graph execution.

    Fail-closed configuration: this is a trusted platform API (like
    ``records.build_execution_record``), so nonsense values raise
    ``ValueError`` loudly at construction instead of being swallowed —
    a negative budget would happen to fail closed, but ``timeout_ms=nan``
    would silently never time out (NaN compares false against every
    limit), which is a fail-OPEN hole. Count-like caps must be real
    integers (booleans rejected); ``timeout_ms`` must be a finite
    number. Zero is a valid, utterly restrictive cap (rejects
    everything), not nonsense.
    """

    max_node_evaluations: int = 10_000
    timeout_ms: float = 1000.0
    max_output_bytes: int = 1_000_000
    # B1: per-value operand/result caps, enforced at the opset evaluation
    # choke point (see the _Limiter docstring for what each one covers).
    max_int_bits: int = 20_000
    max_string_bytes: int = 1_000_000
    max_list_len: int = 100_000
    # B2: cumulative allocation budget over all memoized node results.
    max_total_output_bytes: int = 64 * 1024 * 1024

    _COUNT_FIELDS = (
        "max_node_evaluations",
        "max_output_bytes",
        "max_int_bits",
        "max_string_bytes",
        "max_list_len",
        "max_total_output_bytes",
    )

    def __post_init__(self) -> None:
        for field in self._COUNT_FIELDS:
            value = getattr(self, field)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(
                    f"ExecutionLimits.{field} must be an integer >= 0, "
                    f"got {value!r}"
                )
        timeout = self.timeout_ms
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or timeout < 0
        ):
            raise ValueError(
                f"ExecutionLimits.timeout_ms must be a finite number >= 0, "
                f"got {timeout!r}"
            )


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


def _string_bytes(value: str) -> int:
    """UTF-8 byte length of a string, measured consistently with the output
    guard (which counts ``len(payload.encode("utf-8"))``).

    ``str.isascii()`` is O(1) in CPython (a flag read), giving the exact
    byte count via ``len`` on the hot path — the encode fallback only runs
    for non-ASCII strings, keeping per-application operand checks cheap.
    """
    if value.isascii():
        return len(value)
    return len(value.encode("utf-8"))


# Approximate in-memory footprint constants (bytes) for cumulative
# allocation accounting — deliberately platform-independent (never
# sys.getsizeof) so accounting is deterministic across machines.
_STR_OVERHEAD = 49
_INT_OVERHEAD = 28
_SCALAR_BYTES = 16
_LIST_HEADER = 56
_ELEMENT_SLOT = 8
_MAP_HEADER = 64


def _approx_size(value: Any) -> int:
    """Cheap approximate deep byte size of a JSON-ish value.

    Iterative (no recursion-depth limit) and cycle-safe (a self-referential
    list smuggled in through the input is walked once, not forever). The
    walk costs O(number of objects), not O(bytes): strings contribute an
    O(1) ``isascii``/``len`` measure and ints an O(1) ``bit_length``, so a
    huge string is accounted in constant time once per memoized result.

    The result is an approximate in-memory footprint (content bytes plus
    small per-object constants), NOT the canonical-JSON size the output
    guard measures; a shared object referenced by several memoized results
    is counted once per result, which is deliberately conservative in the
    fail-closed direction. Non-JSON leaf values get a scalar placeholder —
    they fail the output guard regardless.
    """
    total = 0
    seen: set[int] = set()
    stack: list[Any] = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, str):
            total += _STR_OVERHEAD + _string_bytes(current)
        elif isinstance(current, bool) or current is None:
            total += _SCALAR_BYTES
        elif isinstance(current, int):
            total += _INT_OVERHEAD + (current.bit_length() + 7) // 8
        elif isinstance(current, float):
            total += _SCALAR_BYTES + 8
        elif isinstance(current, list):
            if id(current) in seen:
                continue
            seen.add(id(current))
            total += _LIST_HEADER + _ELEMENT_SLOT * len(current)
            stack.extend(current)
        elif isinstance(current, dict):
            if id(current) in seen:
                continue
            seen.add(id(current))
            total += _MAP_HEADER
            for key, item in current.items():
                total += _STR_OVERHEAD + (
                    _string_bytes(key) if isinstance(key, str) else _SCALAR_BYTES
                ) + _ELEMENT_SLOT
                stack.append(item)
        else:
            total += _SCALAR_BYTES
    return total


class _Limiter:
    """Resource guard invoked before every op application (R-18 hardening).

    What is enforced, and where:

    - ``__call__`` fires at the opset's single ``_evaluate`` choke point
      before EVERY op application (including each higher-order element
      application at every nesting depth): the op-application count must
      stay under ``max_node_evaluations`` and the wall clock under
      ``timeout_ms`` (checked between applications).
    - ``check_value`` fires at the same choke point on every op OPERAND
      (after type validation, before the op function runs) and on the
      RESULT (immediately after it is computed): integers must stay at or
      under ``max_int_bits`` bits, strings at or under ``max_string_bytes``
      UTF-8 bytes, lists at or under ``max_list_len`` top-level elements.
      Checks are shallow and O(1) in the value's content so a legal value
      flowing through thousands of applications stays cheap. Maps are not
      per-value capped (map values cannot be amplified by any registry op
      the way multiply amplifies ints or concat/replace amplifies strings);
      they are still caught by the cumulative budget below. Violations
      raise ``OpError(kind='resource_limit')`` which the interpreter
      surfaces as a clean ``status='error'`` result, exactly like
      op-count exhaustion.
    - ``account_result`` runs once per MEMOIZED node result (not per op
      application): the approximate deep size of every value retained in
      the evaluation memo is accumulated, and a run whose memoized results
      together exceed ``max_total_output_bytes`` fails with the typed
      resource_limit error. Per-value caps bound each single result, so
      the total can only grow between applications, which is where all
      budget checks run.

    Known residual (honest): the wall clock is checked BETWEEN op
    applications only. A single op application on legal-size operands can
    still run longer than ``timeout_ms`` inside that application — true
    intra-op interruption is not available in an in-process Python
    interpreter. The operand caps are the designed mitigation: they bound
    each operand to a size at which no registry op's work factor can grow
    unboundedly (e.g. the measured 8.26 s ``number.multiply`` required
    5M-digit operands, ~16.6M bits each, which the 20_000-bit cap rejects
    before the application).
    """

    __slots__ = (
        "_max_evaluations",
        "_timeout_ms",
        "_start",
        "count",
        "_max_int_bits",
        "_max_string_bytes",
        "_max_list_len",
        "_max_total_output_bytes",
        "_allocated",
    )

    def __init__(self, limits: ExecutionLimits, start: float) -> None:
        self._max_evaluations = limits.max_node_evaluations
        self._timeout_ms = limits.timeout_ms
        self._start = start
        self.count = 0
        self._max_int_bits = limits.max_int_bits
        self._max_string_bytes = limits.max_string_bytes
        self._max_list_len = limits.max_list_len
        self._max_total_output_bytes = limits.max_total_output_bytes
        self._allocated = 0

    def __call__(self) -> None:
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

    def check_value(self, op: str, what: str, value: Any) -> None:
        """Per-value operand/result cap check (shallow, per application)."""
        if isinstance(value, str):
            size = _string_bytes(value)
            if size > self._max_string_bytes:
                raise OpError(
                    "resource_limit",
                    f"{op}: {what} is a string of {size} bytes, "
                    f"exceeding max_string_bytes={self._max_string_bytes}",
                )
            return
        if isinstance(value, bool):
            return
        if isinstance(value, int):
            bits = value.bit_length()
            if bits > self._max_int_bits:
                raise OpError(
                    "resource_limit",
                    f"{op}: {what} is an integer of {bits} bits, "
                    f"exceeding max_int_bits={self._max_int_bits}",
                )
            return
        if isinstance(value, list):
            length = len(value)
            if length > self._max_list_len:
                raise OpError(
                    "resource_limit",
                    f"{op}: {what} is a list of {length} elements, "
                    f"exceeding max_list_len={self._max_list_len}",
                )

    def account_result(self, value: Any) -> None:
        """Cumulative allocation accounting for one memoized node result."""
        self._allocated += _approx_size(value)
        if self._allocated > self._max_total_output_bytes:
            raise OpError(
                "resource_limit",
                f"cumulative allocation of memoized results is approximately "
                f"{self._allocated} bytes, exceeding "
                f"max_total_output_bytes={self._max_total_output_bytes}",
            )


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
            result = opset._evaluate(op, inputs, config, self._limiter)
            # B2 once per memoized node result (never per re-reference):
            # the value is retained by the memo, so it is retained memory.
            self._limiter.account_result(result)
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
