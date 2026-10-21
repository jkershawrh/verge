"""Graph IR structural validation and topological ordering.

Semantics (normative, see contracts/schemas/graph.json):
- A graph is ``{ir_version, opset_version, nodes, output_binding}``.
- Node ids match ``^[a-z][a-z0-9_]*$`` and are unique; each node has exactly
  one output (there is no output declaration in the IR — nothing to check).
- A port value / output binding references either the task input
  (``"input"`` or ``"input.key.path"``) or another node's single output
  (``"$node_id"``). Composite literals in node inputs hide behind the
  ``{"literal": ...}`` wrapper; literals are opaque data and are never walked
  for refs.
- ``output_binding`` is a recursive assembly: ``{"ref": ...}`` | array of
  bindings | object whose values are bindings (never itself carrying a
  ``"ref"`` key) | scalar.

``validate_graph`` returns human-readable error strings (empty list = valid)
and never raises for semantic problems — cycles are reported as strings.
``topological_order`` is the raising ordering utility used by callers that
already know the graph is well-formed.

Checks performed:
1. contract-schema conformance via ``verge.contracts`` (contract
   ``verge.graph``) — pattern-level ref syntax, node id/op shape, etc.
2. structural checks that a schema cannot express: duplicate node ids,
   refs to undefined ``$nodes`` (in node inputs and in output_binding),
   semantic ref-path validity, cycles.
3. op-level checks when ``opset_signatures`` is provided (op name ->
   ``{"inputs": {port: type}, "output": type}`` with type names
   ``any/string/number/boolean/null/list/map``): unknown ops, missing/extra
   input ports, shallow type mismatches, higher-order ``list.map`` /
   ``list.filter`` config shape — both the v1.0.0 single-op form
   ``{"op": <known op>, "config": {...}?}`` and the chain form
   ``{"ops": [<op name> | {"op": <known op>, "config": {...}?}, ...]}``
   (per-stage configs; ``list.filter`` chains must end in a
   boolean-compatible op), signature validation of chain entries
   (element-port conflicts, unbound ports), and opset feature floors:
   a graph whose ``opset_version`` pin predates a feature it uses
   (chained ``list.map`` needs 1.1.0; chained ``list.filter`` and
   ``logic.case`` need 1.2.0) is reported as invalid. Pins that do not
   parse as ``x.y.z`` are not floor-compared here — the runtime's
   supported-version gate owns rejecting them.
4. ``input.*`` path resolution when ``input_schema`` is provided (shallow
   walk through explicit ``properties``; unsupported schema constructs
   compose as ``any`` rather than guessing).

Design decisions:
- Structural checks run even when schema conformance fails (defensively
  skipping malformed pieces), so one call reports as much as it can.
- Type checking is intentionally shallow: a ``$ref`` gets the referenced
  node's declared output type; ``input.*`` gets the schema-derived type when
   an input_schema is given, else ``any``; literals get their JSON type
  (``bool`` checked before ``int`` so ``True`` is ``boolean``, not ``number``).
- Cycle detection is recursive DFS with a deterministic (port-sorted)
  dependency order; fine at prototype graph sizes.
"""

from __future__ import annotations

import re
from collections import Counter

from verge.contracts import validation_errors

GRAPH_CONTRACT_ID = "verge.graph"

_REF_RE = re.compile(r"^(input(\.[A-Za-z0-9_-]+)*|\$[a-z][a-z0-9_]*)$")

_TYPE_NAMES = frozenset(
    {"any", "string", "number", "boolean", "null", "list", "map"}
)

_HIGHER_ORDER_OPS = ("list.map", "list.filter")

_COMPOSITION_KEYS = ("anyOf", "oneOf", "allOf", "$ref")

# ---------------------------------------------------------------------------
# ref helpers (shared with verge.ir.canonical)
# ---------------------------------------------------------------------------


def _port_refs(inputs) -> list[tuple[str, object]]:
    """All (port, ref) pairs declared in a node's inputs, port-sorted.

    A port value carrying a ``ref`` key is treated as a reference even when
    malformed (non-string ref, extra keys): the schema reports the shape, the
    structural pass reports the semantics. ``{"literal": ...}`` values never
    contain refs — literals are opaque data.
    """
    if not isinstance(inputs, dict):
        return []
    pairs = [
        (port, value["ref"])
        for port, value in inputs.items()
        if isinstance(value, dict) and "ref" in value
    ]
    return sorted(pairs, key=lambda pair: (pair[0], str(pair[1])))


def _iter_binding_refs(binding):
    """Yield every ref string appearing anywhere in an output_binding."""
    if isinstance(binding, dict):
        if "ref" in binding:
            yield binding["ref"]
        else:
            for value in binding.values():
                yield from _iter_binding_refs(value)
    elif isinstance(binding, list):
        for item in binding:
            yield from _iter_binding_refs(item)


def _is_wellformed_ref(ref) -> bool:
    return isinstance(ref, str) and _REF_RE.fullmatch(ref) is not None


def _deps_map(node_entries, defined):
    """node_id -> sorted list of dependency node ids (existing nodes only)."""
    deps = {}
    for nid, _op, inputs, _node in node_entries:
        if nid is None:
            continue
        targets = set()
        for _port, ref in _port_refs(inputs):
            if isinstance(ref, str) and ref.startswith("$") and ref[1:] in defined:
                targets.add(ref[1:])
        deps[nid] = sorted(targets)
    return deps


def _find_cycle(ids, deps):
    """Return one cycle as a path list ``[a, b, a]`` or None.

    ``ids`` gives the deterministic visit order; ``deps`` maps node id to an
    iterable of dependency ids. Recursive DFS — prototype graph sizes only.
    """
    WHITE, GRAY, BLACK = 0, 1, 2
    color = dict.fromkeys(ids, WHITE)
    stack: list[str] = []

    def dfs(node):
        color[node] = GRAY
        stack.append(node)
        for dep in deps.get(node, ()):
            if dep not in color:
                continue
            state = color[dep]
            if state == GRAY:
                start = stack.index(dep)
                return stack[start:] + [dep]
            if state == WHITE:
                found = dfs(dep)
                if found:
                    return found
        stack.pop()
        color[node] = BLACK
        return None

    for nid in ids:
        if color[nid] == WHITE:
            found = dfs(nid)
            if found:
                return found
    return None


# ---------------------------------------------------------------------------
# shallow typing
# ---------------------------------------------------------------------------


def _json_type_of(value) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if value is None:
        return "null"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "map"
    return "any"


def _input_segments(ref: str) -> list[str]:
    if ref == "input":
        return []
    return ref[len("input."):].split(".")


def _resolve_input_ref(ref: str, input_schema) -> tuple[str | None, str | None]:
    """Shallow-resolve an ``input...`` ref against a JSON Schema.

    Returns ``(verge_type, None)`` on success or ``(None, error)`` when the
    path provably does not resolve. Only explicit ``properties`` walks are
    supported; permissive objects (``type: object`` without ``properties``)
    and unsupported composition (``anyOf``/``$ref``/...) compose as ``any``
    rather than guessing.
    """
    if not isinstance(input_schema, dict):
        return "any", None
    current = input_schema
    for segment in _input_segments(ref):
        if not isinstance(current, dict) or any(k in current for k in _COMPOSITION_KEYS):
            return "any", None
        properties = current.get("properties")
        if isinstance(properties, dict):
            if segment not in properties:
                return None, (
                    f"input ref '{ref}' does not resolve against input_schema: "
                    f"no property '{segment}'"
                )
            current = properties[segment]
        elif current.get("type") == "object":
            return "any", None
        else:
            return None, (
                f"input ref '{ref}' does not resolve against input_schema: "
                f"cannot walk into non-object schema at '{segment}'"
            )
    if not isinstance(current, dict) or any(k in current for k in _COMPOSITION_KEYS):
        return "any", None
    schema_type = current.get("type") if isinstance(current, dict) else None
    mapping = {
        "string": "string",
        "integer": "number",
        "number": "number",
        "boolean": "boolean",
        "null": "null",
        "array": "list",
        "object": "map",
    }
    return mapping.get(schema_type, "any"), None


def _static_port_type(value, output_types, input_schema) -> tuple[str | None, str]:
    """Shallow static type of a port value -> (type name or None, provenance).

    ``None`` means "cannot type yet" (e.g. ref to a node whose op is unknown);
    the caller skips the comparison because a clearer error was already
    reported for the underlying problem.
    """
    if isinstance(value, dict) and "ref" in value and len(value) == 1:
        ref = value["ref"]
        if isinstance(ref, str) and ref.startswith("$"):
            node_type = output_types.get(ref[1:])
            if node_type is None:
                return None, f"output of '{ref}'"
            return node_type, f"output of '{ref}'"
        if isinstance(ref, str):
            if input_schema is not None:
                resolved, ref_error = _resolve_input_ref(ref, input_schema)
                if ref_error is not None or resolved is None:
                    return None, f"input path '{ref}'"
                return resolved, f"input path '{ref}'"
            return "any", f"input path '{ref}'"
        return None, "malformed ref"
    if isinstance(value, dict) and "literal" in value and len(value) == 1:
        return _json_type_of(value["literal"]), "literal"
    if isinstance(value, bool):
        return "boolean", "literal"
    if isinstance(value, (int, float)):
        return "number", "literal"
    if isinstance(value, str):
        return "string", "literal"
    if value is None:
        return "null", "literal"
    return None, "malformed port value"


def _types_compatible(expected, actual) -> bool:
    return expected == "any" or actual == "any" or expected == actual


# ---------------------------------------------------------------------------
# opset signature checking
# ---------------------------------------------------------------------------


def _signature_is_wellformed(signature) -> bool:
    if not isinstance(signature, dict):
        return False
    inputs = signature.get("inputs")
    if not isinstance(inputs, dict):
        return False
    if not all(isinstance(port, str) for port in inputs):
        return False
    if not all(t in _TYPE_NAMES for t in inputs.values()):
        return False
    return signature.get("output", "any") in _TYPE_NAMES


def _version_tuple(version) -> tuple[int, ...] | None:
    """Parse an ``x.y.z`` version string into a comparable tuple (or None)."""
    if not isinstance(version, str):
        return None
    parts = version.split(".")
    if not parts or not all(part.isdigit() for part in parts):
        return None
    return tuple(int(part) for part in parts)


def _feature_floor(op, config) -> tuple[str, str] | None:
    """(feature description, minimum opset version) for post-v1.0.0 features.

    Mirrors the runtime's feature floors (interpreter pin honesty): chained
    ``list.map`` configs were a v1.1.0 feature; chained ``list.filter``
    configs and the ``logic.case`` op are v1.2.0 features. None means the
    op/config combination is legal under every supported pin.
    """
    if op == "logic.case":
        return ("op 'logic.case'", "1.2.0")
    if isinstance(config, dict) and "ops" in config:
        if op == "list.map":
            return ("chained list.map config", "1.1.0")
        if op == "list.filter":
            return ("chained list.filter config", "1.2.0")
    return None


def _floor_errors(label, floor, opset_version) -> list[str]:
    """Pin-honesty errors for one feature floor; empty when the pin covers it."""
    description, minimum = floor
    pin = _version_tuple(opset_version)
    if pin is None:
        # Unparseable/absent pin: not floor-comparable here; the runtime's
        # supported-version gate owns rejecting unknown pins.
        return []
    if pin < _version_tuple(minimum):
        return [
            f"{label}: {description} requires opset_version '{minimum}' "
            f"(graph pins '{opset_version}')"
        ]
    return []


_ENTRY_SHAPE = "{'op': <known op>, 'config': {...}?}"


def _entry_binding_errors(where, element_op, signature, inner) -> list[str]:
    """Signature-aware checks for one chain entry (v1.2, D-016).

    The stage's element binds to the entry op's FIRST declared port; the
    stage config must not claim that port and must bind every remaining
    declared port. Requires a wellformed signature.
    """
    errors: list[str] = []
    ports = list(signature.get("inputs") or {})
    if not ports:
        return errors
    element_port = ports[0]
    remaining = ports[1:]
    if isinstance(inner, dict):
        if element_port in inner:
            errors.append(
                f"{where}: config key '{element_port}' conflicts with the "
                f"element port of '{element_op}'"
            )
        unbound = [port for port in remaining if port not in inner]
    else:
        unbound = list(remaining)
    if unbound:
        errors.append(
            f"{where}: '{element_op}' has no binding for input port(s) "
            f"{', '.join(repr(port) for port in unbound)}"
        )
    return errors


def _chain_config_errors(nid, op, config, signatures, opset_version) -> list[str]:
    """Validate a chain-form higher-order config ``{"ops": [...]}`` (v1.2).

    Entries are op names or ``{"op": ..., "config": {...}?}`` objects. For
    ``list.filter`` chains the FINAL entry's op must be boolean-compatible
    (declared output ``boolean`` or ``any``). Entry feature floors are
    checked one level deep (e.g. a ``logic.case`` stage under a pre-1.2.0
    pin); deeper nesting is the runtime's job.
    """
    label = f"node '{nid}' (op '{op}')"
    chain_shape = '{"ops": [<op name> | {"op": <known op>, "config": {...}?}, ...]}'
    errors: list[str] = []
    if "op" in config:
        errors.append(f"{label}: config cannot mix 'op' and 'ops'")
    extra = sorted(set(config) - {"ops"})
    if extra:
        errors.append(
            f"{label}: config must be {chain_shape} — unexpected keys: {', '.join(extra)}"
        )
    entries = config["ops"]
    if not isinstance(entries, list) or not entries:
        errors.append(
            f"{label}: config['ops'] must be a non-empty list of element-op entries"
        )
        return errors
    final_op = None
    last = len(entries) - 1
    for index, entry in enumerate(entries):
        where = f"{label} chain entry {index}"
        if isinstance(entry, str):
            element_op, inner = entry, None
        elif isinstance(entry, dict):
            entry_extra = sorted(set(entry) - {"op", "config"})
            if entry_extra:
                errors.append(
                    f"{where}: entry must be an op name or {_ENTRY_SHAPE} — "
                    f"unexpected keys: {', '.join(entry_extra)}"
                )
                continue
            if "op" not in entry:
                errors.append(f"{where}: entry must be {_ENTRY_SHAPE} — 'op' is missing")
                continue
            element_op = entry["op"]
            if not isinstance(element_op, str):
                errors.append(f"{where}: entry 'op' must be a known op name")
                continue
            inner = entry.get("config")
            if inner is not None and not isinstance(inner, dict):
                errors.append(f"{where}: entry 'config' must be an object")
                continue
        else:
            errors.append(
                f"{where}: entry must be an op name or {_ENTRY_SHAPE}, "
                f"got {_json_type_of(entry)}"
            )
            continue
        if element_op not in signatures:
            errors.append(f"{where}: unknown element op '{element_op}'")
            continue
        signature = signatures.get(element_op)
        if isinstance(signature, dict) and _signature_is_wellformed(signature):
            errors.extend(_entry_binding_errors(where, element_op, signature, inner))
        floor = _feature_floor(element_op, inner)
        if floor is not None:
            errors.extend(_floor_errors(f"node '{nid}' chain entry {index}", floor, opset_version))
        if index == last:
            final_op = element_op
    if op == "list.filter" and final_op is not None:
        signature = signatures.get(final_op)
        output = signature.get("output", "any") if isinstance(signature, dict) else "any"
        if output not in ("boolean", "any"):
            errors.append(
                f"{label}: list.filter chain's final op '{final_op}' must be "
                f"boolean-compatible, but its output type is '{output}'"
            )
    return errors


def _higher_order_config_errors(nid, op, config, signatures, opset_version) -> list[str]:
    label = f"node '{nid}' (op '{op}')"
    single_shape = '{"op": <known op>, "config": {...}?}'
    chain_shape = '{"ops": [<op name> | {"op": <known op>, "config": {...}?}, ...]}'
    errors: list[str] = []
    if not isinstance(config, dict) or not config:
        errors.append(
            f"{label}: config must be {single_shape} or {chain_shape} — "
            f"element op is missing"
        )
        return errors
    if "ops" in config:
        return _chain_config_errors(nid, op, config, signatures, opset_version)
    extra = sorted(set(config) - {"op", "config"})
    if extra:
        errors.append(
            f"{label}: config must be {single_shape} — unexpected keys: {', '.join(extra)}"
        )
    element_op = config.get("op")
    if not isinstance(element_op, str):
        errors.append(f"{label}: config['op'] must be a known op name")
        return errors
    if element_op not in signatures:
        errors.append(f"{label}: unknown element op '{element_op}' in config")
        return errors
    inner = config.get("config")
    if inner is not None and not isinstance(inner, dict):
        errors.append(f"{label}: config['config'] must be an object")
        return errors
    if op == "list.filter":
        signature = signatures.get(element_op)
        output = signature.get("output", "any") if isinstance(signature, dict) else "any"
        if output not in ("boolean", "any"):
            errors.append(
                f"{label}: list.filter element op '{element_op}' must be "
                f"boolean-compatible, but its output type is '{output}'"
            )
    return errors


def _opset_errors(node_entries, signatures, input_schema, opset_version) -> list[str]:
    errors: list[str] = []
    output_types: dict[str, str] = {}

    for nid, op, _inputs, _node in node_entries:
        if nid is None or op is None:
            continue
        signature = signatures.get(op)
        if signature is None:
            errors.append(f"node '{nid}': unknown op '{op}'")
            continue
        if not _signature_is_wellformed(signature):
            errors.append(
                f"node '{nid}': malformed opset signature for op '{op}' "
                f"(expected {{'inputs': {{port: type}}, 'output': type}})"
            )
            continue
        output_types[nid] = signature.get("output", "any")

    for nid, op, inputs, node in node_entries:
        if nid is None or op is None:
            continue
        signature = signatures.get(op)
        if not _signature_is_wellformed(signature):
            continue
        port_types = signature["inputs"]
        for port in sorted(set(port_types) - set(inputs)):
            errors.append(f"node '{nid}' (op '{op}'): missing input port '{port}'")
        for port in sorted(set(inputs) - set(port_types)):
            errors.append(f"node '{nid}' (op '{op}'): unexpected input port '{port}'")
        for port in sorted(set(inputs) & set(port_types)):
            expected = port_types[port]
            actual, provenance = _static_port_type(inputs[port], output_types, input_schema)
            if actual is None:
                continue
            if not _types_compatible(expected, actual):
                errors.append(
                    f"node '{nid}' (op '{op}'): input port '{port}' expects type "
                    f"'{expected}', got '{actual}' ({provenance})"
                )
        config = node.get("config")
        floor = _feature_floor(op, config)
        if floor is not None:
            errors.extend(_floor_errors(f"node '{nid}'", floor, opset_version))
        if op in _HIGHER_ORDER_OPS:
            errors.extend(
                _higher_order_config_errors(nid, op, config, signatures, opset_version)
            )
    return errors


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------


def validate_graph(
    graph: dict,
    *,
    opset_signatures: dict[str, dict] | None = None,
    input_schema: dict | None = None,
) -> list[str]:
    """Validate a graph; return human-readable error strings (empty = valid).

    Never raises for semantic problems (cycles are reported as strings).
    When ``opset_signatures`` is None, op/port/type checks are skipped and
    only structure is checked; when ``input_schema`` is None, ``input.*``
    paths are accepted as-is. With signatures, higher-order config forms
    (single-op and chained) and opset feature floors are also checked
    against the graph's own ``opset_version`` pin.
    """
    errors: list[str] = []
    errors.extend(validation_errors(graph, GRAPH_CONTRACT_ID))
    if not isinstance(graph, dict):
        return errors

    node_entries: list[tuple[str | None, str | None, dict, dict]] = []
    nodes = graph.get("nodes")
    if isinstance(nodes, list):
        for node in nodes:
            if not isinstance(node, dict):
                continue
            nid = node.get("node_id")
            op = node.get("op")
            inputs = node.get("inputs")
            node_entries.append(
                (
                    nid if isinstance(nid, str) else None,
                    op if isinstance(op, str) else None,
                    inputs if isinstance(inputs, dict) else {},
                    node,
                )
            )

    counts = Counter(nid for nid, _op, _inputs, _node in node_entries if nid is not None)
    for nid, count in sorted(counts.items()):
        if count > 1:
            errors.append(f"duplicate node_id: '{nid}' appears {count} times")

    defined = {nid for nid, _op, _inputs, _node in node_entries if nid is not None}

    for nid, _op, inputs, _node in node_entries:
        label = nid if nid is not None else "<unnamed>"
        for port, ref in _port_refs(inputs):
            if not _is_wellformed_ref(ref):
                errors.append(f"node '{label}' input '{port}': malformed ref {ref!r}")
                continue
            if ref.startswith("$"):
                if ref[1:] not in defined:
                    errors.append(
                        f"node '{label}' input '{port}': reference to undefined node '{ref}'"
                    )
            elif input_schema is not None:
                _resolved, ref_error = _resolve_input_ref(ref, input_schema)
                if ref_error is not None:
                    errors.append(f"node '{label}' input '{port}': {ref_error}")

    for ref in _iter_binding_refs(graph.get("output_binding")):
        if not _is_wellformed_ref(ref):
            errors.append(f"output_binding: malformed ref {ref!r}")
            continue
        if ref.startswith("$"):
            if ref[1:] not in defined:
                errors.append(f"output_binding: reference to undefined node '{ref}'")
        elif input_schema is not None:
            _resolved, ref_error = _resolve_input_ref(ref, input_schema)
            if ref_error is not None:
                errors.append(f"output_binding: {ref_error}")

    ids = [nid for nid, _op, _inputs, _node in node_entries if nid is not None]
    cycle = _find_cycle(ids, _deps_map(node_entries, defined))
    if cycle:
        errors.append("cycle: " + " -> ".join(cycle))

    if opset_signatures is not None:
        errors.extend(
            _opset_errors(
                node_entries, opset_signatures, input_schema, graph.get("opset_version")
            )
        )

    return errors


def topological_order(nodes: list[dict]) -> list[str]:
    """Node ids in dependency order (dependencies first), stable in list order.

    Raises ``ValueError("cycle: ...")`` when the nodes contain a cycle and
    ``ValueError("duplicate node_id: ...")`` on duplicate ids. Refs to nodes
    that are not in the list are ignored — this is a pure ordering utility;
    semantic validation is ``validate_graph``'s job.
    """
    if not isinstance(nodes, list):
        raise ValueError("nodes must be a list")

    entries: list[tuple[str, dict]] = []
    seen: set[str] = set()
    for index, node in enumerate(nodes):
        if not isinstance(node, dict):
            raise ValueError(f"node at index {index} is not an object")
        nid = node.get("node_id")
        if not isinstance(nid, str) or not nid:
            raise ValueError(f"node at index {index} has no node_id")
        if nid in seen:
            raise ValueError(f"duplicate node_id: '{nid}'")
        seen.add(nid)
        entries.append((nid, node))

    ids = [nid for nid, _node in entries]
    idset = set(ids)
    deps: dict[str, list[str]] = {}
    for nid, node in entries:
        targets = set()
        for _port, ref in _port_refs(node.get("inputs")):
            if isinstance(ref, str) and ref.startswith("$") and ref[1:] in idset:
                targets.add(ref[1:])
        deps[nid] = sorted(targets)

    order: list[str] = []
    placed: set[str] = set()
    pending = list(ids)
    while pending:
        chosen = None
        for nid in pending:
            if all(dep in placed for dep in deps[nid]):
                chosen = nid
                break
        if chosen is None:
            cycle = _find_cycle(ids, deps)
            detail = " -> ".join(cycle) if cycle else ", ".join(pending)
            raise ValueError(f"cycle: {detail}")
        order.append(chosen)
        placed.add(chosen)
        pending.remove(chosen)
    return order
