"""Closed pure-op opset v1.2.0 — the only vocabulary the runtime can execute.

Safety posture (normative, AGENTS.md): every executed graph is untrusted
input. This registry is a closed, static table of pure functions over JSON
values:

- no dynamic code construction or execution of any kind
- no module loading at evaluation time; the registry is built once at import
- no network, filesystem, process spawning, or any other I/O
- deterministic: identical inputs and config always produce identical outputs

Types are shallow structural JSON types: ``any``, ``string``, ``number``,
``boolean``, ``null``, ``list``, ``map``. Shallow means only the top-level
value is type-checked; element types are enforced per-op where the op's
semantics require it (e.g. ``list.sum``). Python ``bool`` is never accepted
where ``number`` is declared.

Equality across the opset is VERGE's canonical-JSON equality (see
``verge.hashing``): ``1`` and ``1.0`` are distinct values, and map key
order never matters.

Higher-order ops (``list.map``, ``list.filter``)
------------------------------------------------
The element op is called with the element bound to its FIRST declared input
port. The inner config object (``config.config``) is split in two:

- keys that name the element op's remaining input ports bind those ports
  (e.g. ``{"op": "compare.lt", "config": {"b": 3}}`` filters elements
  less-than 3; ``{"op": "map.get", "config": {"key": "name"}}`` projects a
  field out of a list of maps);
- keys that are not port names are passed as the element op's own config
  (e.g. ``map.get``'s ``default``).

A config key naming the element port itself is rejected — the element owns
that port. Higher-order element ops nest (``list.map`` over ``list.map``)
and remain fully resource-guarded: the internal evaluation choke point
threads the caller's guard through every nesting level, so every element
application at every depth is counted, timeout-checked and
operand/result-capped (see ``_evaluate``).

Chained element ops (``list.map`` since v1.1.0, ``list.filter`` since v1.2.0)
---------------------------------------------------------------------------
Both higher-order ops accept ``{"ops": [<entry>, ...]}`` where each entry
is a bare op name (string) or a single-op config object
``{"op": <name>, "config": {...}?}`` (per-stage config). Each element flows
through the whole chain in ONE pass — entry 1's output is entry 2's input,
and so on. Entries follow the same first-declared-port binding and
inner-config split rules as the single-op form: each stage's element binds
to that stage op's FIRST declared input port, the stage config binds the
remaining declared ports, and non-port keys are the stage op's own config
(e.g. ``map.get``'s ``default``).

Chain entries are validated against their op signatures up front (D-016):
an entry whose remaining declared ports have no stage-config bindings is a
``config`` error raised before any element is applied.

For ``list.filter`` chains the FINAL entry's op must be
boolean-compatible — its declared output must be ``boolean`` or ``any``
(checked at config resolution, statically checkable via
:func:`op_signature`); the per-element dynamic boolean check remains as
defense in depth. Mixing ``"op"`` and ``"ops"`` keys, an empty chain, or
malformed entries are ``config`` errors. Every application at every chain
position goes through the evaluation choke point: a 2-entry chain over N
elements performs exactly ``2N`` counted, timeout-checked, value-capped
element applications (plus one for the map/filter node itself).

``logic.case`` (v1.2.0)
-----------------------
Multi-way threshold mapping: ``logic.case(value: any) -> any`` with config
``{"cases": [{"gte": <number>, "then": <any>}, ...], "default": <any>?}``.
Cases are evaluated in list order and the FIRST case whose
``value >= gte`` holds wins (its ``then`` is returned); with no match the
``default`` is returned, or None when no default is configured. An empty
``cases`` list returns the default. Non-number values (booleans included)
never satisfy a ``gte`` threshold and fail OPEN to the default rather
than erroring. Malformed configs (missing or non-list ``cases``,
non-object case entries, missing or non-number ``gte``, missing ``then``,
unknown fields) are ``config`` errors.

Compatibility alias: ``list.map`` and ``list.filter`` declare their list
port as ``l`` (the v1.0.0 signature), and additionally accept ``list`` as
an alias for that port because the frozen contract example
``contracts/examples/graph.valid.json`` uses ``list``. Providing both is
an error; :func:`op_signature` reports only the canonical ``l``.

``logic.select`` is EAGER by construction: the interpreter resolves every
input port of a node before applying the op, so both branches are evaluated
(and counted) first; only then does select pick one.

Versioning
----------
v1.2.0 is ADDITIVE over v1.1.0 and v1.0.0: no op was removed or
re-signatured; the changes are the chained ``list.filter`` config form,
up-front signature validation of chain entries, and one new bounded op
(``logic.case``). Graphs pinned ``"1.0.0"`` or ``"1.1.0"`` execute
unchanged, so ``OPSET_VERSION`` compares equal to every pin in
:data:`SUPPORTED_OPSET_VERSIONS` (see :class:`_OpsetVersion`). The
interpreter additionally enforces feature floors: chained ``list.map``
configs require a ``"1.1.0"``-or-newer pin, while chained
``list.filter`` configs and ``logic.case`` require ``"1.2.0"``.
"""

from __future__ import annotations

import math
from typing import Any, Callable

from ..hashing import canonical_json

#: Every opset version whose graphs this runtime executes, oldest first.
#: v1.2.0 is additive over v1.1.0 and v1.0.0, so older-pinned graphs still run.
SUPPORTED_OPSET_VERSIONS = ("1.0.0", "1.1.0", "1.2.0")

_SUPPORTED_VERSION_SET = frozenset(SUPPORTED_OPSET_VERSIONS)


class _OpsetVersion(str):
    """The current opset version with backward-compatible pin equality.

    ``str(value)`` is the current version. Because v1.2.0 is additive over
    v1.1.0 and v1.0.0, this runtime still SATISFIES a "1.0.0" or "1.1.0"
    pin: ``==`` answers "does this runtime satisfy this pin?" — True for
    every version in :data:`SUPPORTED_OPSET_VERSIONS`, False for everything
    else. This keeps injected static-verification pins (e.g. wiring's
    ``opset_version=OPSET_VERSION``) accepting graphs compiled with the
    v1.0.0 compiler default while still rejecting unknown versions. Use
    ``str(OPSET_VERSION)`` when the exact current version string matters.
    """

    __slots__ = ()

    def __eq__(self, other):
        if isinstance(other, str) and other in _SUPPORTED_VERSION_SET:
            return True
        return str.__eq__(self, other)

    def __ne__(self, other):
        result = self.__eq__(other)
        if result is NotImplemented:
            return result
        return not result

    def __hash__(self):
        return str.__hash__(self)


#: The opset version this runtime implements (see :class:`_OpsetVersion`
#: for the pin-satisfaction equality semantics).
OPSET_VERSION = _OpsetVersion("1.2.0")


class OpError(ValueError):
    """Raised when op evaluation violates the opset contract.

    ``str(err)`` is always ``"<kind>: <message>"`` — error class plus
    message. ``kind`` is a short snake_case error class (e.g.
    ``type_mismatch``, ``division_by_zero``); ``node`` optionally carries
    the id of the graph node the error is attributed to (set by the
    interpreter, never re-wrapped once set).
    """

    def __init__(self, kind: str, message: str, node: str | None = None) -> None:
        super().__init__(f"{kind}: {message}")
        self.kind = kind
        self.message = message
        self.node = node


# --- shallow structural type checks -----------------------------------------


def _type_name(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (int, float)):
        return "number"
    if value is None:
        return "null"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "map"
    return f"non-json value of type {type(value).__name__}"


def _is_string(value: Any) -> bool:
    return isinstance(value, str)


def _is_number(value: Any) -> bool:
    # bool is a subclass of int in Python; it is NOT a JSON number here.
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_boolean(value: Any) -> bool:
    return isinstance(value, bool)


def _is_list(value: Any) -> bool:
    return isinstance(value, list)


def _is_map(value: Any) -> bool:
    return isinstance(value, dict)


_CHECKS: dict[str, Callable[[Any], bool]] = {
    "string": _is_string,
    "number": _is_number,
    "boolean": _is_boolean,
    "null": lambda v: v is None,
    "list": _is_list,
    "map": _is_map,
    "any": lambda v: True,
}


def _canonical(value: Any, op_name: str) -> str:
    """Canonical JSON of a value; non-serializable values raise OpError."""
    try:
        return canonical_json(value)
    except (TypeError, ValueError) as exc:
        raise OpError(
            "invalid_value",
            f"{op_name}: value is not canonical-JSON serializable ({exc})",
        ) from None


def _json_equal(a: Any, b: Any, op_name: str) -> bool:
    return _canonical(a, op_name) == _canonical(b, op_name)


def _as_index(op_name: str, which: str, value: Any) -> int:
    """Slice bounds are numbers; integral values coerce, others are errors."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    raise OpError("invalid_value", f"{op_name}: {which} must be an integer, got {value!r}")


# --- op implementations (pure functions of (inputs, config)) ----------------


def _op_to_lower(i: dict, c: dict) -> Any:
    return i["value"].lower()


def _op_to_upper(i: dict, c: dict) -> Any:
    return i["value"].upper()


def _op_trim(i: dict, c: dict) -> Any:
    return i["value"].strip()


def _op_split(i: dict, c: dict) -> Any:
    if i["separator"] == "":
        raise OpError("invalid_value", "string.split: separator must not be empty")
    return i["value"].split(i["separator"])


def _op_join(i: dict, c: dict) -> Any:
    for idx, item in enumerate(i["list"]):
        if not _is_string(item):
            raise OpError(
                "type_mismatch",
                f"string.join: list elements must be strings, got {_type_name(item)} at index {idx}",
            )
    return i["separator"].join(i["list"])


def _op_replace(i: dict, c: dict) -> Any:
    return i["value"].replace(i["old"], i["new"])


def _op_string_slice(i: dict, c: dict) -> Any:
    start = _as_index("string.slice", "start", i["start"])
    end = _as_index("string.slice", "end", i["end"])
    return i["value"][start:end]


def _op_string_length(i: dict, c: dict) -> Any:
    return len(i["value"])


def _op_concat(i: dict, c: dict) -> Any:
    return i["a"] + i["b"]


def _op_contains(i: dict, c: dict) -> Any:
    return i["needle"] in i["value"]


def _op_starts_with(i: dict, c: dict) -> Any:
    return i["value"].startswith(i["prefix"])


def _op_ends_with(i: dict, c: dict) -> Any:
    return i["value"].endswith(i["suffix"])


def _op_add(i: dict, c: dict) -> Any:
    return i["a"] + i["b"]


def _op_subtract(i: dict, c: dict) -> Any:
    return i["a"] - i["b"]


def _op_multiply(i: dict, c: dict) -> Any:
    return i["a"] * i["b"]


def _op_divide(i: dict, c: dict) -> Any:
    if i["b"] == 0:
        raise OpError("division_by_zero", "number.divide: divisor is zero")
    return i["a"] / i["b"]


def _op_modulo(i: dict, c: dict) -> Any:
    if i["b"] == 0:
        raise OpError("division_by_zero", "number.modulo: divisor is zero")
    return i["a"] % i["b"]


def _op_negate(i: dict, c: dict) -> Any:
    return -i["a"]


def _op_abs(i: dict, c: dict) -> Any:
    return abs(i["a"])


def _op_floor(i: dict, c: dict) -> Any:
    return math.floor(i["a"])


def _op_ceil(i: dict, c: dict) -> Any:
    return math.ceil(i["a"])


def _op_round(i: dict, c: dict) -> Any:
    # round-half-to-even: deterministic, documented, JSON-representable.
    return round(i["a"])


def _op_min(i: dict, c: dict) -> Any:
    return min(i["a"], i["b"])


def _op_max(i: dict, c: dict) -> Any:
    return max(i["a"], i["b"])


def _op_eq(i: dict, c: dict) -> Any:
    return _json_equal(i["a"], i["b"], "compare.eq")


def _op_ne(i: dict, c: dict) -> Any:
    return not _json_equal(i["a"], i["b"], "compare.ne")


def _ordered_pair(a: Any, b: Any, op_name: str) -> tuple[Any, Any]:
    if (_is_number(a) and _is_number(b)) or (_is_string(a) and _is_string(b)):
        return a, b
    raise OpError(
        "type_mismatch",
        f"{op_name}: operands must be two numbers or two strings, "
        f"got {_type_name(a)} and {_type_name(b)}",
    )


def _op_lt(i: dict, c: dict) -> Any:
    a, b = _ordered_pair(i["a"], i["b"], "compare.lt")
    return a < b


def _op_le(i: dict, c: dict) -> Any:
    a, b = _ordered_pair(i["a"], i["b"], "compare.le")
    return a <= b


def _op_gt(i: dict, c: dict) -> Any:
    a, b = _ordered_pair(i["a"], i["b"], "compare.gt")
    return a > b


def _op_ge(i: dict, c: dict) -> Any:
    a, b = _ordered_pair(i["a"], i["b"], "compare.ge")
    return a >= b


def _op_and(i: dict, c: dict) -> Any:
    return i["a"] and i["b"]


def _op_or(i: dict, c: dict) -> Any:
    return i["a"] or i["b"]


def _op_not(i: dict, c: dict) -> Any:
    return not i["a"]


def _op_select(i: dict, c: dict) -> Any:
    # EAGER: both branches were resolved (and counted) before this runs.
    return i["then"] if i["condition"] else i["else"]


def _op_case(i: dict, c: dict) -> Any:
    """First-match gte threshold mapping; fail-open on non-number values."""
    extra = set(c) - {"cases", "default"}
    if extra:
        raise OpError("config", f"logic.case: unknown config field(s) {sorted(extra)}")
    if "cases" not in c:
        raise OpError("config", "logic.case: config must include a 'cases' list")
    cases = c["cases"]
    if not _is_list(cases):
        raise OpError(
            "config", f"logic.case: config.cases must be a list, got {_type_name(cases)}"
        )
    for index, case in enumerate(cases):
        if not _is_map(case):
            raise OpError(
                "config",
                f"logic.case: cases[{index}] must be an object, got {_type_name(case)}",
            )
        missing = {"gte", "then"} - set(case)
        if missing:
            raise OpError(
                "config",
                f"logic.case: cases[{index}] is missing required field(s) {sorted(missing)}",
            )
        unknown = set(case) - {"gte", "then"}
        if unknown:
            raise OpError(
                "config",
                f"logic.case: cases[{index}] has unknown field(s) {sorted(unknown)}",
            )
        if not _is_number(case["gte"]):
            raise OpError(
                "config",
                f"logic.case: cases[{index}].gte must be a number, "
                f"got {_type_name(case['gte'])}",
            )
    value = i["value"]
    if not _is_number(value):
        # Fail open: non-number values (booleans included) never satisfy a
        # gte threshold, so they fall through to the default, not an error.
        return c.get("default")
    for case in cases:
        if value >= case["gte"]:
            return case["then"]
    return c.get("default")


def _op_list_length(i: dict, c: dict) -> Any:
    return len(i["l"])


def _op_list_concat(i: dict, c: dict) -> Any:
    return i["a"] + i["b"]


def _op_list_reverse(i: dict, c: dict) -> Any:
    return list(reversed(i["l"]))


def _op_list_sort(i: dict, c: dict) -> Any:
    items = i["l"]
    if not items:
        return []
    saw_number = False
    saw_string = False
    for item in items:
        if _is_number(item):
            saw_number = True
        elif _is_string(item):
            saw_string = True
        else:
            raise OpError(
                "inhomogeneous_sort",
                f"list.sort: elements must be all numbers or all strings, "
                f"got {_type_name(item)}",
            )
    if saw_number and saw_string:
        raise OpError(
            "inhomogeneous_sort",
            "list.sort: elements must be all numbers or all strings, got both",
        )
    return sorted(items)  # Timsort: stable


def _op_list_slice(i: dict, c: dict) -> Any:
    start = _as_index("list.slice", "start", i["start"])
    end = _as_index("list.slice", "end", i["end"])
    return i["l"][start:end]


def _op_list_contains(i: dict, c: dict) -> Any:
    needle = i["item"]
    return any(_json_equal(el, needle, "list.contains") for el in i["l"])


def _op_list_distinct(i: dict, c: dict) -> Any:
    seen: set[str] = set()
    out: list = []
    for element in i["l"]:
        key = _canonical(element, "list.distinct")
        if key not in seen:
            seen.add(key)
            out.append(element)
    return out


def _op_list_flatten(i: dict, c: dict) -> Any:
    out: list = []
    for element in i["l"]:
        if _is_list(element):
            out.extend(element)
        else:
            out.append(element)
    return out


def _op_list_sum(i: dict, c: dict) -> Any:
    for idx, element in enumerate(i["l"]):
        if not _is_number(element):
            raise OpError(
                "type_mismatch",
                f"list.sum: elements must be numbers, got {_type_name(element)} at index {idx}",
            )
    # Use the CPython built-in so op arithmetic is bit-identical to the
    # platform's reference oracles (CPython >= 3.12 sum() uses Neumaier
    # compensated summation for floats; a manual fold diverges by ULPs).
    return sum(i["l"])


def _op_map_get(i: dict, c: dict) -> Any:
    key = i["key"]
    if key in i["map"]:
        return i["map"][key]
    if isinstance(c, dict) and "default" in c:
        return c["default"]
    raise OpError("missing_key", f"map.get: key '{key}' not found and no default configured")


def _op_map_keys(i: dict, c: dict) -> Any:
    return list(i["map"].keys())


def _op_map_values(i: dict, c: dict) -> Any:
    return list(i["map"].values())


def _op_map_size(i: dict, c: dict) -> Any:
    return len(i["map"])


def _op_map_has_key(i: dict, c: dict) -> Any:
    return i["key"] in i["map"]


def _op_map_merge(i: dict, c: dict) -> Any:
    return {**i["a"], **i["b"]}  # b wins on conflicts


def _op_identity(i: dict, c: dict) -> Any:
    return i["value"]


# --- registry ---------------------------------------------------------------


class _OpSpec:
    __slots__ = ("name", "inputs", "output", "fn", "higher_order", "aliases")

    def __init__(
        self,
        name: str,
        inputs: dict[str, str],
        output: str,
        fn: Callable[[dict, dict], Any] | None,
        higher_order: bool = False,
        aliases: dict[str, str] | None = None,
    ) -> None:
        self.name = name
        self.inputs = inputs  # dict order is the fixed port order (API norm)
        self.output = output
        self.fn = fn
        self.higher_order = higher_order
        # Compatibility aliases (alias port name -> canonical port name).
        self.aliases = aliases or {}


_REGISTRY: dict[str, _OpSpec] = {
    # string
    "string.to_lower": _OpSpec("string.to_lower", {"value": "string"}, "string", _op_to_lower),
    "string.to_upper": _OpSpec("string.to_upper", {"value": "string"}, "string", _op_to_upper),
    "string.trim": _OpSpec("string.trim", {"value": "string"}, "string", _op_trim),
    "string.split": _OpSpec("string.split", {"value": "string", "separator": "string"}, "list", _op_split),
    "string.join": _OpSpec("string.join", {"list": "list", "separator": "string"}, "string", _op_join),
    "string.replace": _OpSpec(
        "string.replace", {"value": "string", "old": "string", "new": "string"}, "string", _op_replace
    ),
    "string.slice": _OpSpec(
        "string.slice", {"value": "string", "start": "number", "end": "number"}, "string", _op_string_slice
    ),
    "string.length": _OpSpec("string.length", {"value": "string"}, "number", _op_string_length),
    "string.concat": _OpSpec("string.concat", {"a": "string", "b": "string"}, "string", _op_concat),
    "string.contains": _OpSpec(
        "string.contains", {"value": "string", "needle": "string"}, "boolean", _op_contains
    ),
    "string.starts_with": _OpSpec(
        "string.starts_with", {"value": "string", "prefix": "string"}, "boolean", _op_starts_with
    ),
    "string.ends_with": _OpSpec(
        "string.ends_with", {"value": "string", "suffix": "string"}, "boolean", _op_ends_with
    ),
    # number
    "number.add": _OpSpec("number.add", {"a": "number", "b": "number"}, "number", _op_add),
    "number.subtract": _OpSpec("number.subtract", {"a": "number", "b": "number"}, "number", _op_subtract),
    "number.multiply": _OpSpec("number.multiply", {"a": "number", "b": "number"}, "number", _op_multiply),
    "number.divide": _OpSpec("number.divide", {"a": "number", "b": "number"}, "number", _op_divide),
    "number.modulo": _OpSpec("number.modulo", {"a": "number", "b": "number"}, "number", _op_modulo),
    "number.negate": _OpSpec("number.negate", {"a": "number"}, "number", _op_negate),
    "number.abs": _OpSpec("number.abs", {"a": "number"}, "number", _op_abs),
    "number.floor": _OpSpec("number.floor", {"a": "number"}, "number", _op_floor),
    "number.ceil": _OpSpec("number.ceil", {"a": "number"}, "number", _op_ceil),
    "number.round": _OpSpec("number.round", {"a": "number"}, "number", _op_round),
    "number.min": _OpSpec("number.min", {"a": "number", "b": "number"}, "number", _op_min),
    "number.max": _OpSpec("number.max", {"a": "number", "b": "number"}, "number", _op_max),
    # compare
    "compare.eq": _OpSpec("compare.eq", {"a": "any", "b": "any"}, "boolean", _op_eq),
    "compare.ne": _OpSpec("compare.ne", {"a": "any", "b": "any"}, "boolean", _op_ne),
    "compare.lt": _OpSpec("compare.lt", {"a": "any", "b": "any"}, "boolean", _op_lt),
    "compare.le": _OpSpec("compare.le", {"a": "any", "b": "any"}, "boolean", _op_le),
    "compare.gt": _OpSpec("compare.gt", {"a": "any", "b": "any"}, "boolean", _op_gt),
    "compare.ge": _OpSpec("compare.ge", {"a": "any", "b": "any"}, "boolean", _op_ge),
    # logic
    "logic.and": _OpSpec("logic.and", {"a": "boolean", "b": "boolean"}, "boolean", _op_and),
    "logic.or": _OpSpec("logic.or", {"a": "boolean", "b": "boolean"}, "boolean", _op_or),
    "logic.not": _OpSpec("logic.not", {"a": "boolean"}, "boolean", _op_not),
    "logic.select": _OpSpec(
        "logic.select", {"condition": "boolean", "then": "any", "else": "any"}, "any", _op_select
    ),
    "logic.case": _OpSpec("logic.case", {"value": "any"}, "any", _op_case),
    # list
    "list.length": _OpSpec("list.length", {"l": "list"}, "number", _op_list_length),
    "list.map": _OpSpec("list.map", {"l": "list"}, "list", None, higher_order=True,
                       aliases={"list": "l"}),
    "list.filter": _OpSpec("list.filter", {"l": "list"}, "list", None, higher_order=True,
                           aliases={"list": "l"}),
    "list.concat": _OpSpec("list.concat", {"a": "list", "b": "list"}, "list", _op_list_concat),
    "list.reverse": _OpSpec("list.reverse", {"l": "list"}, "list", _op_list_reverse),
    "list.sort": _OpSpec("list.sort", {"l": "list"}, "list", _op_list_sort),
    "list.slice": _OpSpec("list.slice", {"l": "list", "start": "number", "end": "number"}, "list", _op_list_slice),
    "list.contains": _OpSpec("list.contains", {"l": "list", "item": "any"}, "boolean", _op_list_contains),
    "list.distinct": _OpSpec("list.distinct", {"l": "list"}, "list", _op_list_distinct),
    "list.flatten": _OpSpec("list.flatten", {"l": "list"}, "list", _op_list_flatten),
    "list.sum": _OpSpec("list.sum", {"l": "list"}, "number", _op_list_sum),
    # map
    "map.get": _OpSpec("map.get", {"map": "map", "key": "string"}, "any", _op_map_get),
    "map.keys": _OpSpec("map.keys", {"map": "map"}, "list", _op_map_keys),
    "map.values": _OpSpec("map.values", {"map": "map"}, "list", _op_map_values),
    "map.size": _OpSpec("map.size", {"map": "map"}, "number", _op_map_size),
    "map.has_key": _OpSpec("map.has_key", {"map": "map", "key": "string"}, "boolean", _op_map_has_key),
    "map.merge": _OpSpec("map.merge", {"a": "map", "b": "map"}, "map", _op_map_merge),
    # core
    "core.identity": _OpSpec("core.identity", {"value": "any"}, "any", _op_identity),
}


# --- evaluation -------------------------------------------------------------


def _check_output(spec: _OpSpec, result: Any) -> Any:
    """Defense in depth: registry functions must honor their declared output."""
    expected = spec.output
    if expected == "any":
        return result
    if not _CHECKS[expected](result):
        raise OpError(
            "type_mismatch",
            f"{spec.name}: produced {_type_name(result)}, expected {expected}",
        )
    if expected == "number" and isinstance(result, float) and not math.isfinite(result):
        # Non-finite floats have no deterministic canonical JSON encoding.
        raise OpError("invalid_value", f"{spec.name}: produced a non-finite number")
    return result


def _resolve_element_call(op_name: str, config: dict) -> tuple[str, str, dict, dict]:
    """Validate a higher-order config; return the element-op call plan.

    Returns ``(element_op, element_port, port_bindings, element_config)``
    where the element is bound to ``element_port`` (the element op's first
    declared port), ``port_bindings`` binds the remaining declared ports
    from the inner config, and ``element_config`` carries the inner-config
    keys that are not port names (the element op's own config).
    """
    if not isinstance(config, dict) or "op" not in config:
        raise OpError(
            "config",
            f"{op_name}: config must be an object with an 'op' field naming the element op",
        )
    extra = set(config) - {"op", "config"}
    if extra:
        raise OpError("config", f"{op_name}: unknown config field(s) {sorted(extra)}")
    element_op = config["op"]
    if not _is_string(element_op):
        raise OpError("config", f"{op_name}: config.op must be a string, got {_type_name(element_op)}")
    inner = config.get("config", {})
    if not isinstance(inner, dict):
        raise OpError("config", f"{op_name}: config.config must be an object, got {_type_name(inner)}")
    spec = _REGISTRY.get(element_op)
    if spec is None:
        raise OpError("unknown_op", f"{op_name}: unknown element op '{element_op}'")
    ports = list(spec.inputs)
    element_port = ports[0]
    if element_port in inner:
        raise OpError(
            "config",
            f"{op_name}: config.config key '{element_port}' conflicts with the "
            f"element port of '{element_op}'",
        )
    port_bindings = {port: inner[port] for port in ports[1:] if port in inner}
    element_config = {k: v for k, v in inner.items() if k not in spec.inputs}
    return element_op, element_port, port_bindings, element_config


def _resolve_chain_entry(op_name: str, entry) -> tuple[str, str, dict, dict]:
    """Validate one chain entry; return the element-op call plan.

    A chain entry is a bare op name (string) or a single-op config object
    ``{"op": <name>, "config": {...}?}`` — the same shape, first-declared-
    port binding and inner-config split rules as the single-op form.

    v1.2.0 (D-016): chain entries are validated against their op signatures
    up front — every declared port OTHER than the element port must have a
    binding in the stage config, otherwise the entry can never evaluate and
    is rejected as a ``config`` error before any element is applied.
    """
    if _is_string(entry):
        spec = _REGISTRY.get(entry)
        if spec is None:
            raise OpError("unknown_op", f"{op_name}: unknown chain element op '{entry}'")
        plan = (entry, next(iter(spec.inputs)), {}, {})
    elif isinstance(entry, dict):
        plan = _resolve_element_call(op_name, entry)
    else:
        raise OpError(
            "config",
            f"{op_name}: chain entries must be op names or "
            f"{{'op': ..., 'config': ...}} objects, got {_type_name(entry)}",
        )
    element_op, _element_port, port_bindings, _element_config = plan
    spec = _REGISTRY[element_op]
    unbound = [port for port in list(spec.inputs)[1:] if port not in port_bindings]
    if unbound:
        raise OpError(
            "config",
            f"{op_name}: chain entry '{element_op}' has no binding for "
            f"input port(s) {unbound}",
        )
    return plan


def _resolve_plans(op_name: str, config: dict) -> list[tuple[str, str, dict, dict]]:
    """Validate a higher-order config; return the ordered element-call plans.

    Two config forms (chain form: ``list.map`` since v1.1.0,
    ``list.filter`` since v1.2.0):

    - single-op: ``{"op": <name>, "config": {...}?}`` — unchanged v1.0.0;
    - chain: ``{"ops": [<entry>, ...]}`` — each element flows entry1 ->
      entry2 -> ... in one pass (one list traversal, no intermediates).

    Every entry follows the same binding rules; a one-entry list is exactly
    the single-op form. For ``list.filter`` chains the FINAL entry's op
    must be boolean-compatible (declared output ``boolean`` or ``any``) —
    checked here, at config resolution, so it is statically checkable and
    fires even for an empty list; the per-element dynamic boolean check in
    :func:`_apply_elements` remains as defense in depth.
    """
    if not isinstance(config, dict):
        raise OpError(
            "config",
            f"{op_name}: config must be an object, got {_type_name(config)}",
        )
    has_op = "op" in config
    has_ops = "ops" in config
    if has_op and has_ops:
        raise OpError(
            "config",
            f"{op_name}: config cannot mix 'op' and 'ops'",
        )
    if has_ops:
        extra = set(config) - {"ops"}
        if extra:
            raise OpError("config", f"{op_name}: unknown config field(s) {sorted(extra)}")
        entries = config["ops"]
        if not isinstance(entries, list) or not entries:
            raise OpError(
                "config",
                f"{op_name}: config.ops must be a non-empty list of element-op entries",
            )
        plans = [_resolve_chain_entry(op_name, entry) for entry in entries]
        if op_name == "list.filter":
            final_op = plans[-1][0]
            output = _REGISTRY[final_op].output
            if output not in ("boolean", "any"):
                raise OpError(
                    "non_boolean_predicate",
                    f"list.filter: final chain op '{final_op}' must be "
                    f"boolean-compatible, but its output type is '{output}'",
                )
        return plans
    return [_resolve_element_call(op_name, config)]


def _apply_elements(op_name: str, elements: list, config: dict, guard) -> Any:
    """Apply the element op(s) to every element (shared by map and filter).

    For chained configs each element flows through the whole chain in one
    pass — for ``list.filter`` the chain's FINAL result is the predicate
    (the element is kept when it is True). EVERY op application at every
    chain position — and every filter predicate application — goes through
    ``_evaluate`` and therefore through the resource guard: a 2-entry chain
    over N elements performs exactly 2N counted, timeout-checked,
    value-capped applications.
    """
    filtering = op_name == "list.filter"
    plans = _resolve_plans(op_name, config)
    out: list = []
    if filtering:
        final_op = plans[-1][0]
        for element in elements:
            value = element
            for element_op, element_port, port_bindings, element_config in plans:
                call = {element_port: value, **port_bindings}
                value = _evaluate(element_op, call, element_config, guard)
            if not _is_boolean(value):
                raise OpError(
                    "non_boolean_predicate",
                    f"list.filter: element op '{final_op}' returned "
                    f"{_type_name(value)}, expected boolean",
                )
            if value:
                out.append(element)
        return out
    for element in elements:
        value = element
        for element_op, element_port, port_bindings, element_config in plans:
            call = {element_port: value, **port_bindings}
            value = _evaluate(element_op, call, element_config, guard)
        out.append(value)
    return out


def _evaluate(op: str, inputs: dict | None, config: dict | None, guard) -> Any:
    """Single evaluation choke point; package-internal.

    ``guard`` (a zero-argument callable or None) fires before EVERY op
    application, including each element application of higher-order ops at
    every nesting depth. The interpreter passes its resource limiter here;
    the public :func:`evaluate_op` passes None, which keeps the public API
    pure (the guard can only abort, never alter a result) and uncapped.

    Resource caps (R-18): when the guard additionally provides
    ``check_value(op, what, value)`` — the interpreter's limiter does —
    every OPERAND is checked after type validation but BEFORE the op
    function runs, and the RESULT immediately after it is computed
    (shallow, per application: integer bits, string UTF-8 bytes, list
    top-level length). A violation raises ``OpError(kind=
    'resource_limit')`` before/after the application; a plain callable
    guard without the hook keeps the pre-hardening protocol, so guards
    are backwards compatible. Caps only reject executions — they never
    change the value of an admitted one.

    Known residual (honest): nothing here bounds the duration of a single
    op application on legal-size operands; the wall-clock timeout is
    enforced by the between-application guard call only. The operand caps
    are the designed mitigation — see the interpreter's ``_Limiter`` for
    what each cap bounds.
    """
    check_value = None
    if guard is not None:
        guard()
        check_value = getattr(guard, "check_value", None)
    spec = _REGISTRY.get(op)
    if spec is None:
        raise OpError("unknown_op", f"unknown op '{op}'")
    if inputs is None:
        inputs = {}
    if not isinstance(inputs, dict):
        raise OpError("invalid_inputs", f"inputs must be an object, got {_type_name(inputs)}")
    if config is None:
        config = {}
    if not isinstance(config, dict):
        raise OpError("config", f"config must be an object, got {_type_name(config)}")
    if spec.aliases:
        renamed = None
        for alias, canonical in spec.aliases.items():
            if alias in inputs:
                if canonical in inputs:
                    raise OpError(
                        "unknown_port",
                        f"{op}: ports '{canonical}' and '{alias}' are aliases of each "
                        f"other; provide exactly one",
                    )
                if renamed is None:
                    renamed = dict(inputs)
                renamed[canonical] = renamed.pop(alias)
        if renamed is not None:
            inputs = renamed
    extra = set(inputs) - set(spec.inputs)
    if extra:
        raise OpError("unknown_port", f"{op}: unknown input port(s) {sorted(extra)}")
    for port, expected in spec.inputs.items():
        if port not in inputs:
            raise OpError("missing_port", f"{op}: missing required input port '{port}'")
        value = inputs[port]
        if not _CHECKS[expected](value):
            raise OpError(
                "type_mismatch",
                f"{op}: port '{port}' expects {expected}, got {_type_name(value)}",
            )
    if check_value is not None:
        # After type validation, before application: an oversized operand
        # must never reach the op function (e.g. a 5M-digit int multiply).
        for port, value in inputs.items():
            check_value(op, f"input port '{port}'", value)
    if spec.higher_order:
        # Element applications recurse through _evaluate with the same
        # guard: every element operand/result is capped at every depth.
        result = _apply_elements(op, inputs["l"], config, guard)
    else:
        result = _check_output(spec, spec.fn(inputs, config))
    if check_value is not None:
        # Immediately after compute: amplification inside one application
        # (replace/concat/multiply growth) is bounded here.
        check_value(op, "result", result)
    return result


def evaluate_op(op: str, inputs: dict, config: dict | None = None) -> Any:
    """Evaluate one op from the closed registry against its inputs.

    Validates port presence, unknown ports and shallow structural types.
    Raises :class:`OpError` (a ``ValueError`` subclass carrying error class
    and message) for ANY bad value — never any other exception type.
    """
    return _evaluate(op, inputs, config, None)


def op_signature(op: str) -> dict:
    """Declared signature of an op; ``KeyError`` for unknown ops.

    ``list.map`` (v1.1.0) and ``list.filter`` (v1.2.0) accept two config
    forms: the unchanged v1.0.0 single-op form
    ``{"op": <name>, "config": {...}?}`` and the chain form
    ``{"ops": [<name> | {"op": <name>, "config": {...}?}, ...]}`` applying
    each element through the whole chain in one pass (order preserved:
    data flows entry 1 -> entry 2 -> ...). Each stage's element binds to
    that op's first declared port; the stage config binds the remaining
    ports. For ``list.filter`` chains the final op must be
    boolean-compatible (output ``boolean`` or ``any``). The returned
    signature shape is unchanged by the config extensions
    (``higher_order: True`` on both ops; ``logic.case`` is first-order).
    """
    spec = _REGISTRY.get(op)
    if spec is None:
        raise KeyError(op)
    signature: dict = {"inputs": dict(spec.inputs), "output": spec.output}
    if spec.higher_order:
        signature["higher_order"] = True
    return signature


def list_ops() -> list[str]:
    """All op names in the closed registry, sorted (deterministic order)."""
    return sorted(_REGISTRY)
