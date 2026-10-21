"""CBT — permanent revocation with the REAL registry must degrade gracefully.

P4-A limitation #1 remediation: the registry's hardened admit() raises on
permanently-blacklisted content; the engine must convert that into a clean
EngineResult error, never an uncaught exception out of submit().
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.cbt

NOW = "2026-10-21T00:00:00Z"
REPO = Path(__file__).resolve().parents[2]


def _task(family, input_value):
    from verge.backends.families import FAMILIES

    fam = FAMILIES[family]
    return {
        "task_id": "cbtp0000-0000-4000-8000-000000000000",
        "task_type": family,
        "contract_version": "1.0.0",
        "input": input_value,
        "input_schema": fam["input_schema"],
        "output_schema": fam["output_schema"],
        "acceptance": {
            "properties": [{
                "description": "output matches family reference semantics",
                "kind": "differential", "expression": None,
            }],
            "test_cases": [{
                "name": "example", "input": fam["example_input"],
                "expected": fam["reference"](fam["example_input"]),
            }],
        },
        "provenance": {"origin": "test", "created_at": NOW},
    }


def _wired(tmp_path):
    from verge.wiring import build_engine

    return build_engine(root=tmp_path, execution_log=tmp_path / "exec.jsonl")


def test_permanent_revocation_real_registry_graceful(tmp_path):
    """With the REAL registry, permanently-revoked content must produce a
    clean EngineResult error from submit() — never an uncaught ValueError."""
    from verge.hashing import digest_json

    wired = _wired(tmp_path)
    task = _task("data.list.sort_words", {"words": [" b", "a"]})
    r1 = wired.engine.submit(task, now=NOW, seed=0)
    assert r1.status == "ok" and r1.created_capability

    body = {
        "capability_id": r1.capability_id,
        "event_type": "revoke",
        "from_status": "authorized",
        "to_status": "revoked",
        "evidence": {"evidence_ids": [], "policy_id": "policy:default@1",
                     "satisfied_gates": []},
        "reason": "cbt permanent revocation",
        "authority": {"principal": "human:cbt", "method": "human-approval"},
        "recorded_at": NOW,
        "revocation_class": "permanent",
    }
    wired.registry.update_authority({"record_id": digest_json(body), **body})
    assert wired.registry.revocation_class(r1.capability_id) == "permanent"

    # The engine must degrade gracefully, not raise.
    result = wired.engine.submit(task, now=NOW, seed=0)
    assert result.status == "error"
    assert "permanent" in (result.error or "").lower()
