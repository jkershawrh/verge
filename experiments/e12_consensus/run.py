"""E12: the consensus-oracle experiment (Rub 2).

Design (honest two-tier ground truth):
- Task set: the 5 synthetic families (FULL hidden references — proposers
  never see them) + the frozen E10 corpus's 15 tasks (example-level truth
  only, flagged weaker).
- Proposers see the task contract INCLUDING the example input→expected
  (realistic acceptance criteria) but NO reference evaluator.
- Consensus rule: behavioral agreement with >=1 other proposer on the
  probe set (adversarial + seeded, unseen inputs).
- Truth: families — outputs match the hidden reference on ALL probes;
  corpus — output matches the declared expected on the example input.
- The dangerous failure mode measured: two proposers agreeing on a WRONG
  answer (false agreement).

Run: uv run python -m experiments.e12_consensus.run
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from experiments._lib import NOW, write_result
from verge.backends import make_backend
from verge.backends.families import FAMILIES
from verge.compiler import compile_trace_with_errors
from verge.runtime import execute_graph
from verge.verification import generate_cases
from verge.verification.adversarial import adversarial_cases

HERE = Path(__file__).resolve().parent
CORPUS = HERE.parent / "e10-opset-expressiveness" / "corpus.json"
PROPOSERS = ["racmaas:claude-haiku-4-5", "granite3.3:8b", "qwen2.5:7b"]
N_SEEDED_PROBES = 15


def _task_set() -> list[dict]:
    tasks = []
    for family, fam in sorted(FAMILIES.items()):
        tasks.append({
            "task_id": f"fam-{family}", "task_type": family,
            "input_schema": fam["input_schema"],
            "output_schema": fam["output_schema"],
            "example_input": fam["example_input"],
            "example_expected": fam["reference"](fam["example_input"]),
            "truth_tier": "full-reference",
            "reference": fam["reference"],
        })
    for entry in json.loads(CORPUS.read_text())["corpus"]:
        tasks.append({
            "task_id": f"cor-{entry['task_id']}",
            "task_type": entry["task_type"],
            "input_schema": entry["input_schema"],
            "output_schema": entry["output_schema"],
            "example_input": entry["example_input"],
            "example_expected": entry["expected"],
            "truth_tier": "example-only",
            "reference": None,
        })
    return tasks


def _task_contract(spec: dict) -> dict:
    return {
        "task_id": f"e12-{digest_id(spec['task_id'])}-0000-4000-8000-000000000000",
        "task_type": spec["task_type"],
        "contract_version": "1.0.0",
        "input": spec["example_input"],
        "input_schema": spec["input_schema"],
        "output_schema": spec["output_schema"],
        "acceptance": {
            "properties": [{"description": "task semantics",
                            "kind": "differential", "expression": None}],
            "test_cases": [{"name": "example",
                            "input": spec["example_input"],
                            "expected": spec["example_expected"]}],
        },
        "provenance": {"origin": "experiment", "created_at": NOW},
    }


def digest_id(text: str) -> str:
    from verge.hashing import digest_json

    return digest_json(text)[:12]


def _probes(spec: dict) -> list[dict]:
    probes = [spec["example_input"]]
    probes += [p["input"] for p in adversarial_cases(
        spec["input_schema"],
        [{"name": "d", "input": spec["example_input"]}],
    )]
    probes += [p["input"] for p in generate_cases(
        input_schema=spec["input_schema"],
        declared_cases=[{"name": "d", "input": spec["example_input"]}],
        n=N_SEEDED_PROBES, seed=0,
    )]
    return probes


def _run_graph(graph: dict, probes: list[dict]) -> list:
    out = []
    for probe in probes:
        r = execute_graph(graph, probe)
        out.append((r.status, r.output) if r.status == "ok"
                   else (r.status, r.error))
    return out


def _is_correct(spec: dict, outputs: list, probes: list) -> bool:
    if spec["truth_tier"] == "full-reference":
        for probe, (status, value) in zip(probes, outputs):
            if status != "ok":
                return False
            if value != spec["reference"](probe):
                return False
        return True
    # example-only: the example is probes[0]
    status, value = outputs[0]
    return status == "ok" and value == spec["example_expected"]


def main() -> int:
    specs = _task_set()
    results = []
    for spec in specs:
        probes = _probes(spec)
        proposals = {}
        for proposer in PROPOSERS:
            backend = make_backend(proposer, max_attempts=3, timeout_s=300)
            t0 = time.time()
            try:
                trace = backend.solve(_task_contract(spec), seed=0, now=NOW)
                graph, errors = compile_trace_with_errors(trace)
                if graph is None:
                    proposals[proposer] = {"status": "compile-fail",
                                           "error": "; ".join(errors[:2])[:120]}
                else:
                    outputs = _run_graph(graph, probes)
                    proposals[proposer] = {
                        "status": "ok", "outputs": outputs,
                        "correct": _is_correct(spec, outputs, probes),
                    }
            except NotImplementedError as exc:
                proposals[proposer] = {"status": "format-fail",
                                       "error": str(exc)[:120]}
            print(f"[e12] {spec['task_id']} / {proposer}: "
                  f"{proposals[proposer]['status']}"
                  + (f" correct={proposals[proposer]['correct']}"
                     if proposals[proposer]["status"] == "ok" else "")
                  + f" ({time.time() - t0:.0f}s)", flush=True)

        ok = {p: d for p, d in proposals.items() if d["status"] == "ok"}
        members = set()
        pairs = []
        names = list(ok)
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                a, b = names[i], names[j]
                agree = ok[a]["outputs"] == ok[b]["outputs"]
                pairs.append(f"{a}|{b}: {'agree' if agree else 'differ'}")
                if agree:
                    members.update((a, b))
        false_agreements = [
            f"{a}|{b}" for i, a in enumerate(names) for b in names[i + 1:]
            if ok[a]["outputs"] == ok[b]["outputs"]
            and not ok[a]["correct"] and not ok[b]["correct"]
        ]

        results.append({
            "task_id": spec["task_id"], "truth_tier": spec["truth_tier"],
            "statuses": {p: d["status"] for p, d in proposals.items()},
            "solo_correct": sorted(p for p, d in ok.items() if d["correct"]),
            "consensus_admitted": sorted(members),
            "consensus_all_correct": bool(members) and all(
                ok[m]["correct"] for m in members
            ),
            "false_agreements": false_agreements,
            "pairwise": pairs,
        })

    n = len(results)
    with_consensus = [r for r in results if r["consensus_admitted"]]
    precision = (
        sum(1 for r in with_consensus if r["consensus_all_correct"])
        / len(with_consensus)
    ) if with_consensus else None
    solo = {
        p: sum(1 for r in results if p in r["solo_correct"]) for p in PROPOSERS
    }
    payload = {
        "scope": (
            "REAL proposers (claude-haiku D-015; granite3.3:8b; qwen2.5:7b). "
            "Proposers see example input->expected (acceptance criteria) but "
            "no reference evaluator. Consensus = behavioral agreement with "
            ">=1 other proposer on unseen adversarial+seeded probes. Truth: "
            "families = hidden full references; corpus = example-only "
            "(weaker tier, flagged). False agreement = two proposers "
            "behaviorally agreeing on a wrong answer."
        ),
        "backend_kind": "real-api",
        "n_tasks": n,
        "tasks_with_consensus": len(with_consensus),
        "consensus_precision": precision,
        "tasks_with_false_agreements": sum(
            1 for r in results if r["false_agreements"]
        ),
        "solo_correct_counts": solo,
        "results": results,
        "status": "complete",
    }
    out = write_result("e12-consensus", payload)
    print(f"[e12] consensus {len(with_consensus)}/{n} tasks, precision "
          f"{precision}, false-agreement tasks "
          f"{payload['tasks_with_false_agreements']}, solo {solo} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
