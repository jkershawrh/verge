"""E13 runner: the graded coding-task difficulty frontier.

For each ladder task x proposer: solve (with format retries) -> compile
(with one engine-style repair feedback loop replicated inline) -> verify
against hidden references on unseen probes. Also records consensus
agreement per task. Aggregates per level: validity, compile, admission,
consensus, graph size — the "harder to compile together" curve.

Run: uv run python -m experiments.e13_coding_ladder.run
"""

from __future__ import annotations

import sys
import time

from experiments._lib import NOW, write_result
from experiments.e13_coding_ladder.ladder import ladder_tasks, probes_for
from verge.backends import make_backend
from verge.compiler import compile_trace_with_errors
from verge.hashing import digest_json
from verge.runtime import execute_graph

PROPOSERS = ["racmaas:claude-haiku-4-5", "granite3.3:8b", "qwen2.5:7b", "enmaas"]
REPAIR_ROUNDS = 1  # mirrors the engine's bounded repair


def _contract(task: dict) -> dict:
    return {
        "task_id": f"{digest_json(task['task_id'])[:12]}-0000-4000-8000-000000000000",
        "task_type": task["task_type"],
        "contract_version": "1.0.0",
        "input": task["example_input"],
        "input_schema": task["input_schema"],
        "output_schema": task["output_schema"],
        "acceptance": {
            "properties": [{"description": task["description"],
                            "kind": "differential", "expression": None}],
            "test_cases": [{"name": "example",
                            "input": task["example_input"],
                            "expected": task["example_expected"]}],
        },
        "provenance": {"origin": "experiment", "created_at": NOW},
    }


def _propose_and_compile(backend, task: dict):
    """Solve -> compile, with one bounded repair round (engine-mirroring)."""
    try:
        trace = backend.solve(_contract(task), seed=0, now=NOW)
    except NotImplementedError as exc:
        return None, None, "format-fail", str(exc)[:120]
    graph, errors = compile_trace_with_errors(trace)
    if graph is None and REPAIR_ROUNDS > 0 and hasattr(backend, "repair"):
        try:
            trace = backend.repair(
                task_contract := _contract(task), trace,
                [f"compile failed: {e}" for e in errors[:3]],
                seed=0, now=NOW,
            )
            graph, errors = compile_trace_with_errors(trace)
        except NotImplementedError as exc:
            return None, None, "repair-fail", str(exc)[:120]
    if graph is None:
        return None, None, "compile-fail", "; ".join(errors[:2])[:120]
    return graph, trace, "ok", None


def _correct(task: dict, graph: dict, probes: list[dict]) -> bool:
    for probe in probes:
        r = execute_graph(graph, probe)
        if r.status != "ok":
            return False
        if r.output != task["reference"](probe):
            return False
    return True


def main() -> int:
    # Run labels and proposer overrides follow the e1_real interface
    # (949a7e7: "run labels now supported on all runners") — e13 had
    # been missed, and its default run-1 path had already been
    # overwritten once by the enmaas control run; a keyed label is
    # mandatory for envelope-shift re-runs. Default proposer set
    # unchanged (protocol frozen HERE); passing positional models runs
    # a subset/superset and is recorded verbatim in the result.
    args = sys.argv[1:]
    run_label = "run-1"
    proposers = []
    for arg in args:
        if arg.startswith("--run="):
            run_label = arg.split("=", 1)[1]
        else:
            proposers.append(arg)
    proposers = proposers or list(PROPOSERS)

    tasks = ladder_tasks(tasks_per_level=4)
    levels = {}
    for task in tasks:
        probes = probes_for(task)
        proposals = {}
        for proposer in proposers:
            backend = make_backend(proposer, max_attempts=3, timeout_s=300)
            t0 = time.time()
            try:
                graph, trace, status, error = _propose_and_compile(backend, task)
            except Exception as exc:  # one task's backend failure never kills the run
                graph, trace, status, error = None, None, "backend-fail", str(exc)[:120]
            entry = {"status": status}
            if graph is not None:
                outputs = []
                for probe in probes:
                    r = execute_graph(graph, probe)
                    outputs.append((r.status, r.output) if r.status == "ok"
                                   else (r.status, r.error))
                entry["correct"] = _correct(task, graph, probes)
                entry["node_count"] = len(graph["nodes"])
                entry["outputs"] = outputs
            if error:
                entry["error"] = error
            entry["duration_s"] = round(time.time() - t0, 1)
            proposals[proposer] = entry
            print(f"[e13] {task['task_id']} / {proposer}: {status}"
                  + (f" correct={entry.get('correct')}"
                     f" nodes={entry.get('node_count')}" if status == "ok"
                     else "") + f" ({entry['duration_s']}s)", flush=True)

        ok = {p: d for p, d in proposals.items() if d["status"] == "ok"}
        members = set()
        names = list(ok)
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                if ok[names[i]].get("outputs") == ok[names[j]].get("outputs"):
                    members.update((names[i], names[j]))
        level = levels.setdefault(task["level"], {
            "tasks": 0, "format_ok": 0, "compiled": 0, "solo_admitted": 0,
            "solo_admitted_correct": 0, "consensus_tasks": 0,
            "consensus_all_correct": 0, "node_counts": [], "false_agree": 0,
        })
        level["tasks"] += 1
        for p, d in proposals.items():
            if d["status"] != "format-fail":
                level["format_ok"] += 1
            if d["status"] == "ok":
                level["compiled"] += 1
                level["node_counts"].append(d["node_count"])
                if d.get("correct"):
                    level["solo_admitted_correct"] += 1
                else:
                    level["solo_admitted"] += 0
        # admission == correct on hidden references (verification-equivalent)
        level["solo_admitted"] += sum(
            1 for d in proposals.values()
            if d["status"] == "ok" and d.get("correct")
        )
        if members:
            level["consensus_tasks"] += 1
            if all(ok[m].get("correct") for m in members):
                level["consensus_all_correct"] += 1
            elif not any(ok[m].get("correct") for m in members):
                level["false_agree"] += 1

    summary = {}
    for level, stats in levels.items():
        # Denominator from the RUNTIME proposer list, not the module
        # constant: a CLI proposers override (the trio-for-baseline
        # comparability this run used) otherwise understates every rate
        # by len(PROPOSERS)/len(proposers) — exactly the ÷16-vs-÷12 bug
        # found in run-2-v12 after completion. The proposers actually
        # run are recorded verbatim in the payload.
        n_prop = stats["tasks"] * len(proposers)
        counts = sorted(stats["node_counts"]) or [0]
        summary[level] = {
            "tasks": stats["tasks"],
            "format_validity": round(stats["format_ok"] / n_prop, 3),
            "compile_rate": round(stats["compiled"] / n_prop, 3),
            "admission_rate": round(
                stats["solo_admitted"] / n_prop, 3),
            "median_graph_nodes": counts[len(counts) // 2],
            "consensus_tasks": stats["consensus_tasks"],
            "consensus_all_correct": stats["consensus_all_correct"],
            "false_agreement_tasks": stats["false_agree"],
        }
        print(f"[e13] {level}: validity "
              f"{summary[level]['format_validity']}, compile "
              f"{summary[level]['compile_rate']}, admission "
              f"{summary[level]['admission_rate']}, median nodes "
              f"{summary[level]['median_graph_nodes']}", flush=True)

    payload = {
        "scope": (
            "REAL proposers (claude-haiku D-015; granite3.3:8b; qwen2.5:7b), "
            "graded synthetic coding-task ladder D1-D5, hidden references "
            "scored on unseen adversarial+seeded probes. Admission = "
            "correct-on-probes (verification-equivalent for this study). "
            "One bounded repair round (engine-mirroring). The curve maps "
            "where the binding barrier migrates: format -> compile -> "
            "semantics, and how graph size grows with difficulty."
        ),
        "backend_kind": "real-api",
        "proposers": proposers,
        "ladder_digest": digest_json(
            [{"level": t["level"], "id": t["task_id"]} for t in tasks]
        ),
        "per_level": summary,
        "status": "complete",
    }
    out = write_result("e13-coding-ladder", payload, run=run_label)
    print(f"[e13] complete -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
