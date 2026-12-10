"""CDD — contract-driven boundary validation for the VERGE contract family.

Red-first discipline: these tests were written and observed failing before
verge.contracts existed. Every boundary in VERGE validates through these
versioned contracts.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.cdd

REPO = Path(__file__).resolve().parents[2]
SCHEMA_DIR = REPO / "contracts" / "schemas"
EXAMPLE_DIR = REPO / "contracts" / "examples"
MANIFEST = REPO / "contracts" / "manifest.json"

SCHEMA_FOR_EXAMPLE = {
    "task": "verge.task",
    "graph": "verge.graph",
    "capability-manifest": "verge.capability",
    "verification-evidence": "verge.verification-evidence",
    "promotion-record": "verge.promotion-record",
    "execution-record": "verge.execution-record",
    "trace": "verge.trace",
    "experiment-manifest": "verge.experiment",
    "event-envelope": "verge.event-envelope",
}


def test_manifest_lists_exactly_the_schema_files_on_disk():
    manifest = json.loads(MANIFEST.read_text())
    listed = {c["schema"] for c in manifest["contracts"]}
    on_disk = {f"schemas/{p.name}" for p in SCHEMA_DIR.glob("*.json")}
    assert listed == on_disk, f"manifest/disk drift: {listed ^ on_disk}"


def test_manifest_ids_are_unique_and_versioned():
    manifest = json.loads(MANIFEST.read_text())
    entries = manifest["contracts"]
    ids = [c["id"] for c in entries]
    assert len(ids) == len(set(ids))
    assert all(c["version"] and c["stability"] and c["schema"] for c in entries)


def test_every_schema_is_valid_draft_2020_12():
    from jsonschema.validators import Draft202012Validator

    for path in sorted(SCHEMA_DIR.glob("*.json")):
        schema = json.loads(path.read_text())
        Draft202012Validator.check_schema(schema)


@pytest.mark.parametrize("stem", sorted(SCHEMA_FOR_EXAMPLE))
class TestGoldenExamples:
    def test_valid_example_passes(self, stem):
        from verge.contracts import validate

        instance = json.loads((EXAMPLE_DIR / f"{stem}.valid.json").read_text())
        validate(instance, SCHEMA_FOR_EXAMPLE[stem])

    def test_invalid_example_is_rejected(self, stem):
        from verge.contracts import ContractViolation, validate

        instance = json.loads((EXAMPLE_DIR / f"{stem}.invalid.json").read_text())
        with pytest.raises(ContractViolation):
            validate(instance, SCHEMA_FOR_EXAMPLE[stem])


def test_every_schema_has_golden_examples():
    """Every schema ON DISK must have a golden valid+invalid pair —
    derived from the directory, not from the hand-maintained mapping,
    so the next added schema cannot silently skip CDD coverage (the
    event-envelope schema shipped without golden examples and without
    coverage for months, invisible to this very test until the
    2026-12-09 audit — this hardening closes that blindness)."""
    on_disk = {p.stem for p in SCHEMA_DIR.glob("*.json")}
    assert on_disk == set(SCHEMA_FOR_EXAMPLE), (
        f"schema/mapping drift: {on_disk ^ set(SCHEMA_FOR_EXAMPLE)}"
    )
    for stem in on_disk:
        assert (EXAMPLE_DIR / f"{stem}.valid.json").exists(), stem
        assert (EXAMPLE_DIR / f"{stem}.invalid.json").exists(), stem


def test_validate_unknown_contract_raises():
    from verge.contracts import validate

    with pytest.raises(KeyError):
        validate({}, "verge.nonexistent")


def test_validation_errors_are_reported_readably():
    from verge.contracts import validation_errors

    instance = json.loads((EXAMPLE_DIR / "task.invalid.json").read_text())
    errors = validation_errors(instance, "verge.task")
    assert errors, "invalid example must produce errors"
    assert all(isinstance(e, str) and e for e in errors)
    assert any("acceptance" in e for e in errors)


def test_contract_ids_resolve_to_files():
    from verge.contracts import contract_path

    path = contract_path("verge.task")
    assert path.name == "task.json"
    assert path.exists()
