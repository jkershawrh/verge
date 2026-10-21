#!/usr/bin/env python3
"""Generate and freeze the EDD evaluation datasets.

Run: uv run python -m experiments.gen_datasets

Deterministic (fixed seeds). Expected outputs come from the family REFERENCE
semantics (the spec), never from a candidate. Dataset digests are written
into each experiment manifest at generation time — freezing evaluation
before any candidate is measured.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

from verge.backends.families import FAMILIES
from verge.hashing import digest_json

HERE = Path(__file__).resolve().parent

WORDS = [
    "alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf",
    "hotel", "india", "juliet", "kilo", "lima", "mike", "november",
    "oscar", "papa", "quebec", "romeo", "sierra", "tango",
]
LOCALS = ["alice", "Bob", "CAROL", "dave", "Eve", "frank", "Grace", "heidi"]
DOMAINS = ["Example.COM", "mail.example.org", "TEST.io", "verge.dev"]


def _spaces(rng: random.Random) -> str:
    return " " * rng.randint(0, 2)


def _gen_input(family: str, rng: random.Random) -> dict:
    if family == "data.string.normalize_email_list":
        n = rng.randint(1, 8)
        return {
            "emails": [
                f"{_spaces(rng)}{rng.choice(LOCALS)}@{rng.choice(DOMAINS)}{_spaces(rng)}"
                for _ in range(n)
            ]
        }
    if family in ("data.list.sort_words", "data.string.upper_join", "data.list.reverse_words"):
        n = rng.randint(1, 8)
        return {
            "words": [
                f"{_spaces(rng)}{rng.choice(WORDS)}{_spaces(rng)}"
                for _ in range(n)
            ]
        }
    if family == "data.number.abs_sum":
        n = rng.randint(1, 10)
        return {"values": [rng.randint(-50, 50) for _ in range(n)]}
    raise ValueError(family)


def _dataset(seed: int, per_family: int) -> list[dict]:
    cases = []
    for family in sorted(FAMILIES):
        rng = random.Random(f"{family}|{seed}")
        for i in range(per_family):
            inp = _gen_input(family, rng)
            cases.append(
                {
                    "case_id": f"{family}#{i}",
                    "task_type": family,
                    "input": inp,
                    "expected": FAMILIES[family]["reference"](inp),
                }
            )
    return cases


def _write_dataset(path: Path, cases: list[dict]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(json.dumps(c, sort_keys=True) + "\n" for c in cases)
    path.write_text(body)
    return digest_json(cases)


def _write_manifest(exp_id: str, hypothesis: str, dataset_path: Path,
                    digest: str, n: int, baselines: list[str],
                    success: dict, failure: dict, command: str) -> None:
    manifest = {
        "experiment_id": exp_id,
        "hypothesis": hypothesis,
        "baselines": baselines,
        "frozen_dataset": {"path": str(dataset_path.relative_to(HERE)),
                           "sha256": digest, "n_cases": n},
        "controlled_variables": ["opset_version", "verification_policy",
                                 "task_families", "seeds"],
        "success_thresholds": success,
        "failure_thresholds": failure,
        "runner": {"command": command, "entry": None},
        "created_at": "2026-10-21T00:00:00Z",
        "status": "declared",
    }
    (HERE / exp_id / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    )


def main() -> None:
    e1 = _dataset(seed=1001, per_family=10)
    d1 = _write_dataset(HERE / "e1-sim" / "dataset.jsonl", e1)
    _write_manifest(
        "e1-sim",
        "Backends alpha and beta produce traces that compile to graphs which "
        "are structurally identical or behaviorally equivalent on the frozen "
        "set; identity is measured separately from equivalence.",
        HERE / "e1-sim" / "dataset.jsonl", d1, len(e1),
        ["direct-codegen"],
        {"behavioral_equivalence_rate": 0.9, "structural_identity_reported": True},
        {"execution_error_rate": 0.05},
        "uv run python -m experiments.e1_sim.run",
    )

    e2 = _dataset(seed=1002, per_family=8)
    d2 = _write_dataset(HERE / "e2-selfcompile" / "dataset.jsonl", e2)
    _write_manifest(
        "e2-selfcompile",
        "Compiled capabilities reproduce the backend's reference outputs on "
        "first pass and on all subsequent registry executions with zero LLM "
        "calls.",
        HERE / "e2-selfcompile" / "dataset.jsonl", d2, len(e2),
        ["always-llm"],
        {"output_match_rate": 1.0, "subsequent_llm_calls": 0},
        {"output_mismatch_rate": 0.0},
        "uv run python -m experiments.e2_selfcompile.run",
    )

    e5 = _dataset(seed=1003, per_family=12)
    d5 = _write_dataset(HERE / "e5-cumulative" / "dataset.jsonl", e5)
    heldout = _dataset(seed=9999, per_family=6)
    dh = _write_dataset(HERE / "e5-cumulative" / "heldout.jsonl", heldout)
    _write_manifest(
        "e5-cumulative",
        "Registry evolution across rounds reduces LLM calls and total cost "
        "per verified task versus always-llm, no-memory and static-registry "
        "arms, with equal or better held-out correctness.",
        HERE / "e5-cumulative" / "dataset.jsonl", d5, len(e5),
        ["always-llm", "no-memory", "static-registry", "cascade-only"],
        {"heldout_correctness_ge_baseline": True,
         "llm_calls_lt_always_llm": True},
        {"heldout_correctness_drop_gt": 0.0},
        "uv run python -m experiments.e5_cumulative.run",
    )
    # heldout digest recorded in a sidecar so the manifest stays single-dataset
    (HERE / "e5-cumulative" / "heldout.digest.json").write_text(
        json.dumps({"path": "heldout.jsonl", "sha256": dh,
                    "n_cases": len(heldout), "seed": 9999}, indent=2) + "\n"
    )

    e8 = _dataset(seed=1005, per_family=10)
    d8 = _write_dataset(HERE / "e8-transfer" / "dataset.jsonl", e8)
    _write_manifest(
        "e8-transfer",
        "A capability qualified by backend alpha is retrieved and executed "
        "by backend beta with zero re-reasoning calls and correct outputs.",
        HERE / "e8-transfer" / "dataset.jsonl", d8, len(e8),
        ["beta-from-scratch"],
        {"transfer_correctness": 1.0, "transfer_llm_calls": 0},
        {"transfer_mismatch_rate": 0.0},
        "uv run python -m experiments.e8_transfer.run",
    )

    for exp in ("e1-sim", "e2-selfcompile", "e5-cumulative", "e8-transfer"):
        cases = json.loads(json.dumps(_read(HERE / exp / "dataset.jsonl")))
        print(f"{exp}: {len(cases)} cases frozen")

    print("e6-economics uses the e5 dataset; e7 scenarios are hand-authored.")


def _read(path: Path) -> list:
    return [json.loads(line) for line in path.read_text().splitlines() if line]


if __name__ == "__main__":
    main()
