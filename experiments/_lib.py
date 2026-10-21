"""Shared experiment-runner helpers."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from verge.hashing import digest_json

HERE = Path(__file__).resolve().parent
NOW = "2026-10-21T00:00:00Z"


def load_dataset(name: str) -> list[dict]:
    path = HERE / name / "dataset.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def load_heldout() -> list[dict]:
    path = HERE / "e5-cumulative" / "heldout.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def task_for(case: dict) -> dict:
    from verge.backends.families import FAMILIES

    fam = FAMILIES[case["task_type"]]
    return {
        "task_id": f"exp-{digest_json(case['case_id'])[:12]}-0000-4000-8000-000000000000",
        "task_type": case["task_type"],
        "contract_version": "1.0.0",
        "input": case["input"],
        "input_schema": fam["input_schema"],
        "output_schema": fam["output_schema"],
        "acceptance": {
            "properties": [{
                "description": "output matches family reference semantics",
                "kind": "differential", "expression": None,
            }],
            "test_cases": [{
                "name": "declared", "input": case["input"],
                "expected": case["expected"],
            }],
        },
        "provenance": {"origin": "experiment", "created_at": NOW},
    }


def write_result(experiment_id: str, payload: dict, run: str = "run-1") -> Path:
    payload.setdefault("experiment_id", experiment_id)
    payload["ran_at"] = NOW
    payload["environment"] = {
        "python": sys.version.split()[0],
        "verge": __import__("verge").__version__,
        "commit": subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, cwd=HERE).stdout.strip(),
    }
    out = HERE / experiment_id.replace("-", "_") / "results" / run / "result.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2) + "\n")
    return out
