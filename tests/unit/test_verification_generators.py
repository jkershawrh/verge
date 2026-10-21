"""TDD — deterministic, schema-plausible case generation for verification.

Red-first discipline: these tests were observed failing (collection error —
module absent) before verge.verification.generators existed.

The generator contract:
- deterministic: random.Random(seed), no global randomness
- schema-driven synthesis for simple shapes (object with properties of type
  string / array-of-string / number / boolean)
- mutation of declared case inputs (drop / duplicate / flip-case / trim) for
  deeper shapes, so generated cases stay schema-plausible
- every generated case is validated against input_schema; invalid candidates
  are discarded and regenerated within a bounded attempt budget
- returns exactly n cases, or fewer when the schema makes that impossible
  (documented, never silently padded)
"""

import copy

import pytest

pytestmark = pytest.mark.unit

SIMPLE_SCHEMA = {
    "type": "object",
    "required": ["name", "tags", "count", "active"],
    "properties": {
        "name": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "count": {"type": "number"},
        "active": {"type": "boolean"},
    },
}

STRING_ONLY_SCHEMA = {
    "type": "object",
    "required": ["s"],
    "properties": {
        "s": {"type": "string"},
        "xs": {"type": "array", "items": {"type": "string"}},
    },
}

DEEP_SCHEMA = {
    "type": "object",
    "required": ["user"],
    "properties": {
        "user": {
            "type": "object",
            "required": ["name", "emails"],
            "properties": {
                "name": {"type": "string"},
                "emails": {"type": "array", "items": {"type": "string"}},
            },
        }
    },
}

PATTERN_STRING_SCHEMA = {
    "type": "string",
    "pattern": "^[a-z]+@[a-z]+\\.[a-z]+$",
}

DECLARED_DEEP = [
    {
        "name": "seed-0",
        "input": {
            "user": {
                "name": "Alice",
                "emails": [
                    "Alice@Example.COM",
                    "bob@example.com",
                    "carol@example.com",
                    "dave@Example.com",
                    "erin@example.com",
                    "frank@Example.COM",
                ],
            }
        },
    },
    {
        "name": "seed-1",
        "input": {
            "user": {
                "name": "Bob",
                "emails": ["bob@example.com", "robert@Example.com"],
            }
        },
    },
]


def _validator(schema):
    from jsonschema import Draft202012Validator

    return Draft202012Validator(schema)


def test_generate_cases_deterministic_for_same_seed():
    from verge.verification.generators import generate_cases

    a = generate_cases(input_schema=SIMPLE_SCHEMA, declared_cases=[], n=20, seed=7)
    b = generate_cases(input_schema=SIMPLE_SCHEMA, declared_cases=[], n=20, seed=7)
    assert a == b


def test_generate_cases_different_seed_differs():
    from verge.verification.generators import generate_cases

    a = generate_cases(input_schema=SIMPLE_SCHEMA, declared_cases=[], n=20, seed=7)
    b = generate_cases(input_schema=SIMPLE_SCHEMA, declared_cases=[], n=20, seed=8)
    assert a != b


def test_generate_cases_exact_n_for_simple_schema():
    from verge.verification.generators import generate_cases

    cases = generate_cases(input_schema=SIMPLE_SCHEMA, declared_cases=[], n=25, seed=3)
    assert len(cases) == 25


def test_generate_cases_simple_schema_all_valid():
    from verge.verification.generators import generate_cases

    cases = generate_cases(input_schema=SIMPLE_SCHEMA, declared_cases=[], n=30, seed=3)
    validator = _validator(SIMPLE_SCHEMA)
    assert all(validator.is_valid(case["input"]) for case in cases)


def test_generate_cases_case_shape():
    from verge.verification.generators import generate_cases

    cases = generate_cases(input_schema=SIMPLE_SCHEMA, declared_cases=[], n=15, seed=1)
    for case in cases:
        assert set(case) == {"name", "input"}
        assert isinstance(case["name"], str)
    assert len({c["name"] for c in cases}) == len(cases)


def test_generate_cases_synthesizes_declared_types():
    from verge.verification.generators import generate_cases

    cases = generate_cases(input_schema=SIMPLE_SCHEMA, declared_cases=[], n=30, seed=9)
    assert cases
    for case in cases:
        value = case["input"]
        assert isinstance(value["name"], str)
        assert isinstance(value["tags"], list)
        assert all(isinstance(t, str) for t in value["tags"])
        assert isinstance(value["count"], (int, float))
        assert not isinstance(value["count"], bool)
        assert isinstance(value["active"], bool)


def test_generate_cases_strings_from_fixed_alphabet():
    from verge.verification.generators import ALPHABET, generate_cases

    cases = generate_cases(input_schema=STRING_ONLY_SCHEMA, declared_cases=[], n=20, seed=9)
    chars = set()
    for case in cases:
        chars |= set(case["input"]["s"])
        for s in case["input"]["xs"]:
            chars |= set(s)
    assert chars, "expected non-empty synthesized strings"
    assert chars <= set(ALPHABET)


def test_generate_cases_deep_schema_mutates_declared_cases():
    from verge.verification.generators import generate_cases

    cases = generate_cases(
        input_schema=DEEP_SCHEMA, declared_cases=DECLARED_DEEP, n=15, seed=11
    )
    assert len(cases) == 15
    validator = _validator(DEEP_SCHEMA)
    assert all(validator.is_valid(case["input"]) for case in cases)


def test_generate_cases_deep_schema_without_declared_returns_empty():
    from verge.verification.generators import generate_cases

    # Documented honest limitation: deeper-than-simple shapes are only ever
    # produced by mutating declared inputs; with no seeds, nothing can be
    # generated. Fewer-than-n (here zero) is returned, never padded.
    cases = generate_cases(input_schema=DEEP_SCHEMA, declared_cases=[], n=10, seed=1)
    assert cases == []


def test_generate_cases_constrained_schema_returns_fewer_but_valid():
    from verge.verification.generators import generate_cases

    cases = generate_cases(
        input_schema=PATTERN_STRING_SCHEMA,
        declared_cases=[{"name": "d0", "input": "alice@example.com"}],
        n=10,
        seed=5,
    )
    assert 1 <= len(cases) < 10, "tight pattern must yield fewer than n cases"
    validator = _validator(PATTERN_STRING_SCHEMA)
    assert all(validator.is_valid(case["input"]) for case in cases)
    again = generate_cases(
        input_schema=PATTERN_STRING_SCHEMA,
        declared_cases=[{"name": "d0", "input": "alice@example.com"}],
        n=10,
        seed=5,
    )
    assert cases == again


def test_generate_cases_zero_n_returns_empty():
    from verge.verification.generators import generate_cases

    assert generate_cases(input_schema=SIMPLE_SCHEMA, declared_cases=[], n=0, seed=0) == []


def test_generate_cases_never_mutates_declared_cases():
    from verge.verification.generators import generate_cases

    snapshot = copy.deepcopy(DECLARED_DEEP)
    generate_cases(input_schema=DEEP_SCHEMA, declared_cases=DECLARED_DEEP, n=10, seed=2)
    assert DECLARED_DEEP == snapshot
