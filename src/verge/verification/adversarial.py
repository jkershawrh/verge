"""Adversarial case generation (R-17).

The seeded generator draws from a FIXED, documented distribution (strings
≤12 chars from a fixed ASCII alphabet, arrays ≤8 elements, small numbers).
That distribution is a learnable target: a graph can be exactly correct
on-distribution and wrong beyond it (demonstrated: ``string.slice(0,12)``
passed all seeded gates — experiments/adversarial/REPORT.md, V1).

This module produces schema-valid inputs that are HOSTILE to that
distribution: boundary and beyond-boundary lengths, unicode, whitespace
variants, empty structures, extreme magnitudes, high-precision floats.
Deterministic (a fixed catalogue, no randomness). Every case is validated
against the input schema and must be canonical-JSON representable.

Honesty: adversarial cases close the KNOWN distribution gap; they are not a
proof of correctness and do not make verification complete — an attacker
who learns THIS catalogue can adapt too. Distribution robustness is an
arms race; the structural fixes (independent oracles, discrimination
requirements) remain Phase 5 (R-15/R-17).
"""

from __future__ import annotations

import json
from typing import Any

from jsonschema import Draft202012Validator

_HOSTILE_STRINGS = [
    "",
    " ",
    "\t",
    "a" * 12,   # seeded boundary
    "a" * 13,   # one past the boundary
    "x" * 64,
    "x" * 1000,
    "é" * 20,
    "中文测试数据" * 4,
    "🚀🔥verge🔥🚀",
    "a b\tc\nd",
    "-" * 40,
    "0" * 32,
    "MixedCASE@Example.COM",
    " lead",
    "trail ",
    "  both  ",
]

_HOSTILE_INTS = [0, 1, -1, 7, 42, -(10**6), 10**6, 10**12, -(10**12), 10**15]
_HOSTILE_FLOATS = [
    0.5, -0.5, 0.1, 0.30000000000000004, 1e12, -1e12, 123.456789012345,
]
_HOSTILE_ARRAY_SIZES = [0, 1, 9, 12]  # 0/1 edge, 9/12 beyond the seeded 8
_SCALAR_TYPES = ("string", "number", "integer", "boolean")


def adversarial_cases(
    input_schema: dict, declared_cases: list, *, max_cases: int = 15
) -> list[dict]:
    """Deterministic, schema-valid, distribution-hostile input cases.

    Returns ``[{"name": str, "input": value}]``, at most ``max_cases``.
    For deeper-than-simple schemas, declared inputs are mutated with
    hostile element splices instead of synthesis.
    """
    schema = input_schema or {}
    properties = schema.get("properties") if isinstance(schema, dict) else None
    simple = (
        isinstance(properties, dict)
        and bool(properties)
        and all(_is_simple_property(p) for p in properties.values())
    )
    if simple:
        candidates = _synthesized(properties)
    else:
        candidates = _mutated(declared_cases)

    validator = Draft202012Validator(schema) if schema else None
    seen: set[str] = set()
    out: list[dict] = []
    for i, value in enumerate(candidates):
        if len(out) >= max_cases:
            break
        try:
            key = json.dumps(value, sort_keys=True, allow_nan=False)
        except (TypeError, ValueError):
            continue
        if key in seen:
            continue
        if validator is not None and not validator.is_valid(value):
            continue
        seen.add(key)
        out.append({"name": f"adversarial-{i:04d}", "input": value})
    return out


def _is_simple_property(prop: Any) -> bool:
    if not isinstance(prop, dict):
        return False
    t = prop.get("type")
    if t in _SCALAR_TYPES:
        return True
    if t == "array":
        items = prop.get("items")
        return isinstance(items, dict) and items.get("type") in _SCALAR_TYPES
    return False


def _hostile_values(type_name: str) -> list:
    if type_name == "string":
        return list(_HOSTILE_STRINGS)
    if type_name == "integer":
        return list(_HOSTILE_INTS)
    if type_name == "number":
        return _HOSTILE_INTS[:5] + list(_HOSTILE_FLOATS)
    if type_name == "boolean":
        return [True, False]
    return [None]


def _synthesized(properties: dict) -> list[dict]:
    """Compose whole-object candidates from per-property hostile values."""
    array_props = {
        name: p for name, p in properties.items()
        if p.get("type") == "array"
    }
    scalar_props = {
        name: p for name, p in properties.items()
        if p.get("type") in _SCALAR_TYPES
    }
    candidates: list[dict] = []

    def base_object() -> dict:
        obj = {}
        for name, p in scalar_props.items():
            obj[name] = _hostile_values(p.get("type"))[0]
        for name in array_props:
            obj[name] = []
        return obj

    if array_props:
        # Sizes beyond and at the boundaries, filled with hostile elements
        # from several deterministic fill patterns (variety at every size).
        for size in _HOSTILE_ARRAY_SIZES:
            for offset in (0, 3, 7):
                obj = base_object()
                for name, p in array_props.items():
                    pool = _hostile_values(
                        p.get("items", {}).get("type", "string")
                    )
                    obj[name] = [
                        pool[(i + offset) % len(pool)] for i in range(size)
                    ]
                candidates.append(obj)
        # One very large array of the most hostile elements.
        obj = base_object()
        for name, p in array_props.items():
            pool = _hostile_values(p.get("items", {}).get("type", "string"))
            obj[name] = [pool[(i * 7) % len(pool)] for i in range(50)]
        candidates.append(obj)
    if scalar_props:
        obj = base_object()
        for name, p in scalar_props.items():
            pool = _hostile_values(p.get("type"))
            obj[name] = pool[len(pool) // 2]
        candidates.append(obj)
        obj = base_object()
        for name, p in scalar_props.items():
            pool = _hostile_values(p.get("type"))
            obj[name] = pool[-1]
        candidates.append(obj)
    if not candidates:
        candidates.append(base_object())
    return candidates


def _mutated(declared_cases: list) -> list[dict]:
    """Splice hostile elements into declared inputs (deeper schemas)."""
    out: list[dict] = []
    for case in declared_cases:
        value = case.get("input") if isinstance(case, dict) else case
        if not isinstance(value, dict):
            continue
        for key, item in value.items():
            if isinstance(item, list) and item:
                for hostile in _HOSTILE_STRINGS[:6]:
                    mutated = {
                        k: (list(v) if isinstance(v, list) else v)
                        for k, v in value.items()
                    }
                    mutated[key] = list(item[:-1]) + [hostile]
                    out.append(mutated)
                mutated = {
                    k: (list(v) if isinstance(v, list) else v)
                    for k, v in value.items()
                }
                mutated[key] = list(item) * 3  # beyond-boundary length
                out.append(mutated)
        out.append({k: (list(v) if isinstance(v, list) else v)
                    for k, v in value.items()})
    return out
