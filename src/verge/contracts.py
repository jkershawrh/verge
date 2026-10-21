"""Versioned contract loading and validation — the CDD boundary.

Every VERGE boundary (task intake, graph IR, capability admission, evidence,
promotion, execution, traces, experiments) validates through the versioned
JSON Schemas in ``contracts/``. This module is the single loader/validator.

Contract discovery order:
1. ``VERGE_CONTRACTS_DIR`` environment variable (explicit override)
2. nearest ``contracts/manifest.json`` walking up from this file
   (editable installs resolve to the repository root)
3. nearest ``contracts/manifest.json`` walking up from the cwd
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator


class ContractViolation(Exception):
    """Raised when an instance does not satisfy a VERGE contract."""


def _find_contracts_dir() -> Path:
    env = os.environ.get("VERGE_CONTRACTS_DIR")
    if env:
        candidate = Path(env)
        if (candidate / "manifest.json").is_file():
            return candidate
        raise RuntimeError(f"VERGE_CONTRACTS_DIR={env} has no manifest.json")

    here = Path(__file__).resolve()
    for base in [here.parent, *here.parents]:
        if (base / "contracts" / "manifest.json").is_file():
            return base / "contracts"

    cwd = Path.cwd().resolve()
    for base in [cwd, *cwd.parents]:
        if (base / "contracts" / "manifest.json").is_file():
            return base / "contracts"

    raise RuntimeError(
        "contracts directory not found; set VERGE_CONTRACTS_DIR to the "
        "repository contracts/ directory"
    )


CONTRACTS_DIR = _find_contracts_dir()


@lru_cache(maxsize=1)
def _manifest() -> dict:
    return json.loads((CONTRACTS_DIR / "manifest.json").read_text())


@lru_cache(maxsize=None)
def _schema_file_for(contract_id: str) -> Path:
    for entry in _manifest()["contracts"]:
        if entry["id"] == contract_id:
            return CONTRACTS_DIR / entry["schema"]
    raise KeyError(f"unknown contract id: {contract_id}")


def contract_path(contract_id: str) -> Path:
    """Filesystem path of a contract's schema."""
    return _schema_file_for(contract_id)


@lru_cache(maxsize=None)
def load_schema(contract_id: str) -> dict:
    """Load the JSON Schema for a contract id (e.g. 'verge.task')."""
    return json.loads(_schema_file_for(contract_id).read_text())


@lru_cache(maxsize=None)
def _validator(contract_id: str) -> Draft202012Validator:
    return Draft202012Validator(load_schema(contract_id))


def _error_lines(instance: Any, contract_id: str) -> list[str]:
    errors = sorted(
        _validator(contract_id).iter_errors(instance),
        key=lambda e: list(map(str, e.absolute_path)),
    )
    return [
        f"{'.'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}"
        for e in errors
    ]


def validation_errors(instance: Any, contract_id: str) -> list[str]:
    """All violation messages for an instance; empty list when valid."""
    return _error_lines(instance, contract_id)


def validate(instance: Any, contract_id: str) -> None:
    """Validate an instance against a contract; raise ContractViolation."""
    errors = _error_lines(instance, contract_id)
    if errors:
        shown = "; ".join(errors[:10])
        more = f" (+{len(errors) - 10} more)" if len(errors) > 10 else ""
        raise ContractViolation(f"{contract_id} violation: {shown}{more}")
