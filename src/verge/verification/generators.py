"""Deterministic, schema-plausible input case generation for verification.

Strategy:
- **Simple shapes** (object whose properties are string / array-of-string /
  array-of-number / array-of-integer / number / boolean) are synthesized
  directly: strings from a fixed alphabet, arrays of length 0..8, small
  ints/floats.
- **Deeper shapes** are produced by *mutating declared case inputs*
  (drop / duplicate / flip-case / trim / replace elements, plus scalar
  flips) so generated cases stay schema-plausible.

Every candidate is validated against ``input_schema`` (draft 2020-12);
invalid candidates are discarded and regenerated within a bounded attempt
budget. Generation is fully deterministic (``random.Random(seed)``; no global
randomness, no clock, no environment reads).

Honest limitations (documented, never papered over):
- returns exactly ``n`` cases, or **fewer** when the schema makes that
  impossible — never silently padded
- a deeper-than-simple schema with no declared cases cannot be generated at
  all (mutation needs seeds) and yields an empty list
- property-level constraints (pattern, minLength, format...) are not
  interpreted by the synthesizer; they simply reject synthesized candidates,
  which falls back to mutation and then to fewer cases
"""

from __future__ import annotations

import copy
import random
from typing import Any

from jsonschema import Draft202012Validator

from verge.hashing import canonical_json

#: Fixed alphabet for synthesized strings. The distribution a claim_scope can
#: refer to when it says "strings from a fixed ASCII alphabet".
ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789@._- "

_MAX_ATTEMPTS_PER_CASE = 40
_MAX_ARRAY_LEN = 8
_MAX_STRING_LEN = 12
_NUMBER_RANGE = 1000
_FLOAT_DIGITS = 6

_SIMPLE_SCALAR_TYPES = ("string", "number", "integer", "boolean")


def generate_cases(
    *,
    input_schema: dict,
    declared_cases: list[dict],
    n: int,
    seed: int,
) -> list[dict]:
    """Generate ``n`` deterministic, schema-valid test cases.

    Args:
        input_schema: JSON Schema (draft 2020-12) every generated input must
            satisfy.
        declared_cases: task acceptance test cases (dicts with an ``input``
            key; raw values are tolerated). Used as mutation seeds for
            deeper-than-simple schemas, and as a fallback when synthesis
            cannot satisfy schema constraints. Never mutated.
        n: desired number of cases.
        seed: deterministic seed.

    Returns:
        list of ``{"name": str, "input": value}`` case dicts, exactly ``n``
        when possible, otherwise fewer (see module docstring). Generation
        stops at the first slot that cannot be filled within the attempt
        budget.
    """
    rng = random.Random(seed)
    validator = Draft202012Validator(input_schema)
    declared_inputs = [
        value
        for value in (_declared_input(case) for case in declared_cases)
        if value is not _MISSING
    ]
    simple = _is_simple_object_schema(input_schema)

    if not simple and not declared_inputs:
        # Deeper-than-simple shape with no seeds: documented impossibility.
        return []

    seen: set[str] = set()
    cases: list[dict] = []
    for index in range(max(n, 0)):
        value = _generate_one(
            rng=rng,
            simple=simple,
            input_schema=input_schema,
            declared_inputs=declared_inputs,
            validator=validator,
            seen=seen,
        )
        if value is _MISSING:
            break
        cases.append({"name": f"generated-{index:04d}", "input": value})
    return cases


class _Missing:
    """Sentinel for "no candidate could be produced" (distinct from None)."""


_MISSING = _Missing()


def _generate_one(
    *,
    rng: random.Random,
    simple: bool,
    input_schema: dict,
    declared_inputs: list[Any],
    validator: Draft202012Validator,
    seen: set[str],
) -> Any:
    primary = "synthesize" if simple else "mutate"
    # Fallback: when a simple shape's constraints reject every synthesized
    # candidate, mutate declared inputs instead (schema-plausible by origin).
    secondary = "mutate" if simple and declared_inputs else None
    half = _MAX_ATTEMPTS_PER_CASE // 2

    for attempt in range(_MAX_ATTEMPTS_PER_CASE):
        strategy = primary
        if secondary is not None and attempt >= half:
            strategy = secondary
        if strategy == "synthesize":
            value = _synthesize_simple_object(input_schema, rng)
        else:
            value = _mutate(rng.choice(declared_inputs), rng)
        if validator.is_valid(value):
            key = canonical_json(value)
            if key not in seen:
                seen.add(key)
                return value
    return _MISSING


def _declared_input(case: Any) -> Any:
    if isinstance(case, dict) and "input" in case:
        return case["input"]
    if isinstance(case, dict) and set(case) <= {"name", "expected"}:
        return _MISSING  # test-case-shaped but no input value to use
    return case


def _is_simple_object_schema(schema: Any) -> bool:
    """True for 'object with properties of type string/array-of-string/
    number/boolean' — the shapes the synthesizer can generate natively."""
    if not isinstance(schema, dict):
        return False
    schema_type = schema.get("type")
    if schema_type is not None and schema_type != "object":
        return False
    properties = schema.get("properties")
    if not isinstance(properties, dict) or not properties:
        return False
    for prop in properties.values():
        if not _is_simple_property(prop):
            return False
    return True


def _is_simple_property(prop: Any) -> bool:
    if not isinstance(prop, dict):
        return False
    prop_type = prop.get("type")
    if prop_type in _SIMPLE_SCALAR_TYPES:
        return True
    if prop_type == "array":
        items = prop.get("items")
        return (
            isinstance(items, dict)
            and items.get("type") in _SIMPLE_SCALAR_TYPES
        )
    return False


def _synthesize_simple_object(schema: dict, rng: random.Random) -> dict:
    return {
        name: _synthesize_property(prop, rng)
        for name, prop in schema.get("properties", {}).items()
    }


def _synthesize_property(prop: dict, rng: random.Random) -> Any:
    prop_type = prop.get("type")
    if prop_type == "string":
        return _random_string(rng)
    if prop_type == "integer":
        return rng.randint(-_NUMBER_RANGE, _NUMBER_RANGE)
    if prop_type == "number":
        if rng.random() < 0.5:
            return rng.randint(-_NUMBER_RANGE, _NUMBER_RANGE)
        return round(rng.uniform(-_NUMBER_RANGE, _NUMBER_RANGE), _FLOAT_DIGITS)
    if prop_type == "boolean":
        return rng.random() < 0.5
    if prop_type == "array":
        items_type = prop.get("items", {}).get("type", "string")
        return [
            _synthesize_property({"type": items_type}, rng)
            for _ in range(rng.randint(0, _MAX_ARRAY_LEN))
        ]
    return None


def _random_string(rng: random.Random) -> str:
    return "".join(
        rng.choice(ALPHABET) for _ in range(rng.randint(0, _MAX_STRING_LEN))
    )


def _mutate(value: Any, rng: random.Random) -> Any:
    """Return a mutated copy of a declared input; the original is untouched."""
    return _mutate_in_place(copy.deepcopy(value), rng)


def _mutate_in_place(value: Any, rng: random.Random) -> Any:
    if isinstance(value, dict):
        if not value:
            return value
        key = rng.choice(list(value))
        if rng.random() < 0.25:
            del value[key]  # may violate "required" — validation will reject
        else:
            value[key] = _mutate_in_place(value[key], rng)
        return value

    if isinstance(value, list):
        if not value:
            return value
        index = rng.randrange(len(value))
        element = value[index]
        op = rng.choice(
            ("drop", "duplicate", "flip_case", "trim", "mutate_element", "replace")
        )
        if op == "drop":
            del value[index]
        elif op == "duplicate":
            value.insert(index, element)
        elif op == "flip_case":
            value[index] = (
                element.swapcase() if isinstance(element, str)
                else _mutate_in_place(element, rng)
            )
        elif op == "trim":
            value[index] = (
                element.strip() if isinstance(element, str)
                else _mutate_in_place(element, rng)
            )
        elif op == "replace" and isinstance(element, str):
            # fresh content, preserved structure: keeps the case schema-plausible
            # (validation-gated) while enlarging the distinct-case space
            value[index] = _random_string(rng)
        else:
            value[index] = _mutate_in_place(element, rng)
        return value

    if isinstance(value, bool):  # before int: bool is an int subclass
        return not value
    if isinstance(value, str):
        return value.swapcase() if rng.random() < 0.5 else value.strip()
    if isinstance(value, int):
        return value + rng.choice((-2, -1, 1, 2))
    if isinstance(value, float):
        return round(value + rng.choice((-1.5, -0.5, 0.5, 1.5)), _FLOAT_DIGITS)
    return value
