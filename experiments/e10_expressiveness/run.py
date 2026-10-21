"""E10: opset expressiveness benchmark (measure before building).

Runs the frozen 15-task corpus (realistic data-transformation classes,
pre-classified expressibility hypotheses) through the REAL engine with a
frontier proposer (racmaas claude-haiku). Measures admission per class and
builds the failure-gap taxonomy that ranks the opset v1.2/v2 agenda.

A task 'admitted' = the proposer produced a compilable graph that passed
verification (static + property on the declared example + adversarial
cases + differential vs the corpus-expected semantics via the family
oracle... note: corpus tasks have no family oracle; the oracle seam falls
back to None → differential skipped; property evidence on the declared
expected example gates admission).

Run: uv run python -m experiments.e10_expressiveness.run
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

from experiments._lib import NOW, write_result
from verge.backends import make_backend
from verge.wiring import build_engine

HERE = Path(__file__).resolve().parent
CORPUS = HERE.parent / "e10-opset-expressiveness" / "corpus.json"
PROPOSER = "racmaas:claude-haiku-4-5"


def _task_for(entry: dict) -> dict:
    return {
        "task_id": f"e10-{entry['task_id']}-0000-4000-8000-000000000000",
        "task_type": entry["task_type"],
        "contract_version": "1.0.0",
        "input": entry["example_input"],
        "input_schema": entry["input_schema"],
        "output_schema": entry["output_schema"],
        "acceptance": {
            "properties": [{
                "description": entry["description"],
                "kind": "differential", "expression": None,
            }],
            "test_cases": [{
                "name": "example", "input": entry["example_input"],
                "expected": entry["expected"],
            }],
        },
        "provenance": {"origin": "experiment", "created_at": NOW},
    }


def main() -> int:
    corpus = json.loads(CORPUS.read_text())["corpus"]
    with tempfile.TemporaryDirectory() as tmp:
        wired = build_engine(
            root=Path(tmp), backend=make_backend(PROPOSER, max_attempts=3,
                                                 timeout_s=300),
            execution_log=Path(tmp) / "exec.jsonl",
        )
        engine = wired.engine
        outcomes = []
        for entry in corpus:
            t0 = time.time()
            result = engine.submit(_task_for(entry), now=NOW, seed=0)
            admitted = result.created_capability
            # Verify reuse correctness on the declared example.
            reuse_ok = None
            if admitted:
                r2 = engine.submit(_task_for(entry), now=NOW, seed=0)
                reuse_ok = (r2.status == "ok"
                            and r2.output == entry["expected"])
            outcomes.append({
                "task_id": entry["task_id"],
                "class": entry["class"],
                "hypothesis_expressible": entry["expected_expressible"],
                "admitted": admitted,
                "reuse_correct": reuse_ok,
                "hypothesis_confirmed": admitted == entry["expected_expressible"],
                "error": (result.error or "")[:200] if not admitted else None,
                "duration_s": round(time.time() - t0, 1),
            })
            print(f"[e10] {entry['task_id']} ({entry['class']}): "
                  f"{'ADMITTED' if admitted else 'not admitted'} "
                  f"[hypothesis: {'expressible' if entry['expected_expressible'] else 'gap: ' + entry.get('blocking_gap', '?')}]",
                  flush=True)

    by_class = {}
    for o in outcomes:
        by_class.setdefault(o["class"], []).append(o["admitted"])
    class_coverage = {
        cls: f"{sum(v)}/{len(v)}" for cls, v in by_class.items()
    }
    gaps = {}
    for entry, o in zip(corpus, outcomes):
        if not o["admitted"]:
            key = entry.get("blocking_gap", "unclassified (proposer failed)")
            gaps[key] = gaps.get(key, 0) + 1

    n_admitted = sum(o["admitted"] for o in outcomes)
    confirmed = sum(o["hypothesis_confirmed"] for o in outcomes)
    payload = {
        "scope": (
            "REAL frontier proposer (racmaas claude-haiku, D-015), frozen "
            "15-task corpus of realistic transformation classes with "
            "pre-declared expressibility hypotheses. Corpus tasks have no "
            "family oracle → differential skipped; admission is gated by "
            "static + property evidence on the declared example plus "
            "adversarial cases. 'Not admitted' conflates opset gaps with "
            "proposer failures — the gap taxonomy distinguishes them via "
            "the pre-classified blocking_gap where confirmed."
        ),
        "backend_kind": "real-api",
        "proposer": PROPOSER,
        "coverage": f"{n_admitted}/{len(outcomes)}",
        "hypothesis_confirmations": f"{confirmed}/{len(outcomes)}",
        "class_coverage": class_coverage,
        "gap_taxonomy": gaps,
        "outcomes": outcomes,
        "thresholds": {
            "coverage_measured": True,
            "gap_taxonomy_reported": True,
        },
        "status": "complete",
    }
    out = write_result("e10-opset-expressiveness", payload)
    print(f"[e10] coverage {payload['coverage']}, gaps: {gaps} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
