"""TDD — adversarial case generation (R-17).

Red-first: the catalogue and the wiring integration did not exist. The
integration test reproduces the adversarial V1 bypass end-to-end (a
truncating graph that passes seeded verification) and must fail closed
once adversarial cases flow into differential verification.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
NOW = "2026-10-21T00:00:00Z"

FAMILY = "data.string.normalize_email_list"


def _schema():
    from verge.backends.families import FAMILIES

    return FAMILIES[FAMILY]["input_schema"], FAMILIES[FAMILY]["example_input"]


def test_catalogue_exists_and_is_schema_valid():
    from verge.verification.adversarial import adversarial_cases

    schema, declared_input = _schema()
    cases = adversarial_cases(
        schema, [{"name": "d", "input": declared_input}]
    )
    assert len(cases) >= 8
    from jsonschema import Draft202012Validator

    validator = Draft202012Validator(schema)
    for case in cases:
        validator.validate(case["input"])
        json.dumps(case["input"])  # canonical-JSON representable


def test_catalogue_exceeds_the_seeded_distribution_limits():
    """The seeded generator caps strings at 12 chars and arrays at 8
    elements; the adversarial catalogue MUST exceed both (that gap is the
    bypass)."""
    from verge.verification.adversarial import adversarial_cases

    schema, declared_input = _schema()
    cases = adversarial_cases(schema, [{"name": "d", "input": declared_input}])
    max_len = max(
        len(e) for c in cases for e in c["input"]["emails"]
    )
    max_arr = max(len(c["input"]["emails"]) for c in cases)
    assert max_len > 12, "catalogue must include strings beyond 12 chars"
    assert max_arr > 8, "catalogue must include arrays beyond 8 elements"


def test_catalogue_includes_unicode_and_empty_structures():
    from verge.verification.adversarial import adversarial_cases

    schema, declared_input = _schema()
    cases = adversarial_cases(schema, [{"name": "d", "input": declared_input}])
    blob = json.dumps([c["input"] for c in cases], ensure_ascii=False)
    assert any(ord(ch) > 127 for ch in blob), "unicode must be present"
    assert any(c["input"]["emails"] == [] for c in cases), "empty array present"


def test_catalogue_is_deterministic():
    from verge.verification.adversarial import adversarial_cases

    schema, declared_input = _schema()
    declared = [{"name": "d", "input": declared_input}]
    a = adversarial_cases(schema, declared)
    b = adversarial_cases(schema, declared)
    assert a == b


def test_number_families_get_hostile_numbers():
    from verge.backends.families import FAMILIES
    from verge.verification.adversarial import adversarial_cases

    fam = FAMILIES["data.number.abs_sum"]
    cases = adversarial_cases(
        fam["input_schema"],
        [{"name": "d", "input": fam["example_input"]}],
    )
    values = [v for c in cases for v in c["input"]["values"]]
    assert any(abs(v) >= 1e12 for v in values), "extreme magnitudes present"
    assert any(isinstance(v, float) and v != int(v) for v in values), \
        "high-precision floats present"
