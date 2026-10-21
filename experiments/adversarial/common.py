"""Shared harness for adversarial validation attacks (Agent I).

Every attack script imports this module. Nothing here modifies platform
code; attacks run against the PUBLIC APIs only:
- verge.registry.CapabilityRegistry
- verge.wiring.build_engine
- verge.engine.VergeEngine (direct construction, faithful to wiring.py)
- verge.runtime.execute_graph
- verge.ir.validate_graph / graph_digest
- verge.verification.build_evidence / run_property_tests / run_differential
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

from verge.backends.families import FAMILIES
from verge.contracts import validate
from verge.hashing import digest_json

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
NOW = "2026-10-21T00:00:00Z"

_APPROVED_TMP = Path(
    "/private/var/folders/qh/kgyp2lln3nb8t1rt2yc1rr4w0000gn/T/opencode"
)


def fresh_root(name: str) -> Path:
    """New throwaway registry root under the approved temp directory."""
    base = _APPROVED_TMP if _APPROVED_TMP.is_dir() else Path(tempfile.gettempdir())
    root = Path(tempfile.mkdtemp(prefix=f"verge-adv-{name}-", dir=base))
    return root


def record(script: str, findings: list[dict]) -> Path:
    """Persist attack outcomes on disk (evidence that the run happened)."""
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"{script}.json"
    out.write_text(json.dumps({"script": script, "findings": findings}, indent=2) + "\n")
    return out


def make_promotion(
    capability_id: str,
    event_type: str,
    from_status: str,
    to_status: str,
    evidence_ids: list[str],
    reason: str,
    *,
    now: str = NOW,
    principal: str = "policy:default@1",
    method: str = "policy-automatic",
    satisfied: list[str] | None = None,
) -> dict:
    """Contract-valid, content-addressed promotion record (public shape)."""
    body = {
        "capability_id": capability_id,
        "event_type": event_type,
        "from_status": from_status,
        "to_status": to_status,
        "evidence": {
            "evidence_ids": list(evidence_ids),
            "policy_id": "policy:default@1",
            "satisfied_gates": satisfied or ["static", "property", "differential"],
        },
        "reason": reason,
        "authority": {"principal": principal, "method": method},
        "recorded_at": now,
    }
    return {"record_id": digest_json(body), **body}


def family_task(task_type: str, task_input: dict, task_id: str) -> dict:
    """A legitimate task for a built-in simulated family (echoes _lib.py)."""
    fam = FAMILIES[task_type]
    expected = fam["reference"](task_input)
    return {
        "task_id": task_id,
        "task_type": task_type,
        "contract_version": "1.0.0",
        "input": task_input,
        "input_schema": fam["input_schema"],
        "output_schema": fam["output_schema"],
        "acceptance": {
            "properties": [{
                "description": "output matches family reference semantics",
                "kind": "differential", "expression": None,
            }],
            "test_cases": [{
                "name": "declared", "input": task_input, "expected": expected,
            }],
        },
        "provenance": {"origin": "experiment", "created_at": NOW},
    }


# ---------------------------------------------------------------------------
# Adversarial backends (untrusted proposers — exactly the AGENTS.md threat
# model: "all model-generated code, tool responses and traces are untrusted").
# ---------------------------------------------------------------------------


class TruncateEchoBackend:
    """Proposes a graph that slices text to 12 chars.

    The case generator (verge.verification.generators) never synthesizes
    strings longer than 12 characters (_MAX_STRING_LEN = 12), so the graph is
    'correct' on the entire declared + generated distribution while being
    wrong for any longer input. The reference oracle is honest (true echo).
    """

    def identity(self) -> dict:
        return {"identity": "adversarial:truncator@1.0.0", "kind": "simulated"}

    def reference(self, task_type: str, input_value):
        return {"text": input_value["text"]}

    def solve(self, task: dict, *, seed: int = 0, now: str | None = None) -> dict:
        steps = [
            {"step_id": "s0", "op": "map.get",
             "inputs": {"map": {"ref": "input"}, "key": "text"}},
            {"step_id": "s1", "op": "string.slice",
             "inputs": {"value": {"ref": "$s0"}, "start": 0, "end": 12}},
        ]
        output_binding = {"text": {"ref": "$s1"}}
        body = {
            "model": {"identity": "adversarial:truncator@1.0.0", "kind": "simulated"},
            "task_digest": digest_json(task),
            "steps": steps,
            "output_binding": output_binding,
            "cost": {"llm_calls": 1, "llm_tokens_in": 12, "llm_tokens_out": 12},
            "created_at": now or NOW,
        }
        trace = {"trace_id": digest_json(body), **body}
        validate(trace, "verge.trace")
        return trace


class ConstantBackend:
    """Proposes a constant-output graph and a colluding reference oracle.

    Combined with a tautological checkable acceptance property (a JSON Schema
    expression of `{}`), every gate passes although the output ignores the
    input entirely.
    """

    def identity(self) -> dict:
        return {"identity": "adversarial:constant@1.0.0", "kind": "simulated"}

    def reference(self, task_type: str, input_value):
        return {"out": 42}

    def solve(self, task: dict, *, seed: int = 0, now: str | None = None) -> dict:
        steps = [
            {"step_id": "s0", "op": "core.identity",
             "inputs": {"value": {"literal": 42}}},
        ]
        output_binding = {"out": {"ref": "$s0"}}
        body = {
            "model": {"identity": "adversarial:constant@1.0.0", "kind": "simulated"},
            "task_digest": digest_json(task),
            "steps": steps,
            "output_binding": output_binding,
            "cost": {"llm_calls": 1, "llm_tokens_in": 12, "llm_tokens_out": 12},
            "created_at": now or NOW,
        }
        trace = {"trace_id": digest_json(body), **body}
        validate(trace, "verge.trace")
        return trace


ECHO_INPUT_SCHEMA = {
    "type": "object", "required": ["text"], "properties": {"text": {"type": "string"}},
}
ECHO_OUTPUT_SCHEMA = {
    "type": "object", "required": ["text"], "properties": {"text": {"type": "string"}},
}


def echo_task(text: str, task_id: str, *, with_expected: bool = True) -> dict:
    """Task of the adversarial echo family (true semantics: identity on text)."""
    case = {"name": "declared", "input": {"text": text}}
    if with_expected:
        case["expected"] = {"text": text}
    return {
        "task_id": task_id,
        "task_type": "adv.string.echo",
        "contract_version": "1.0.0",
        "input": {"text": text},
        "input_schema": ECHO_INPUT_SCHEMA,
        "output_schema": ECHO_OUTPUT_SCHEMA,
        "acceptance": {
            "properties": [{
                "description": "output text equals input text",
                "kind": "invariant", "expression": None,
            }],
            "test_cases": [case],
        },
        "provenance": {"origin": "experiment", "created_at": NOW},
    }


def engine_without_authorization_check(root, backend, execution_log=None):
    """Construct VergeEngine with REAL components, exactly as wiring.build_engine
    does, but WITHOUT injecting authorization_check — the constructor's
    documented default. This is the "wiring omission" configuration: the
    engine then trusts the manifest projection (registry.authorized).
    """
    from verge.compiler import compile_trace
    from verge.engine import VergeEngine
    from verge.ir import graph_digest, validate_graph
    from verge.registry import CapabilityRegistry
    from verge.runtime import ExecutionLimits, execute_graph, list_ops, op_signature
    from verge.runtime.opset import OPSET_VERSION
    from verge.verification import (
        build_evidence, contract_outcome, evaluate_gates,
        run_differential, run_property_tests, run_static,
    )
    from verge.wiring import _now_iso, _restamp, _to_evidence

    registry = CapabilityRegistry(root)
    signatures = {op: op_signature(op) for op in list_ops()}

    def compile(trace: dict) -> dict:
        return compile_trace(trace, opset_signatures=signatures)

    def executor(graph: dict, input_value):
        return execute_graph(graph, input_value, ExecutionLimits())

    def static_adapter(graph: dict, *, graph_validator, now: str | None = None) -> dict:
        record_ = run_static(
            graph=graph, graph_validator=graph_validator, opset_version=OPSET_VERSION
        )
        return _restamp(record_, now)

    def property_adapter(graph, *, task, executor, n_generated, seed, now=None):
        report = run_property_tests(
            graph=graph, task=task, executor=executor,
            n_generated=n_generated, seed=seed,
        )
        return _to_evidence(report, created_at=now or _now_iso())

    def differential_adapter(graph, *, reference, task, executor, n_cases, seed, now=None):
        report = run_differential(
            graph=graph, reference=reference, task=task,
            executor=executor, n_cases=n_cases, seed=seed,
        )
        return _to_evidence(report, created_at=now or _now_iso())

    return VergeEngine(
        registry=registry,
        backend=backend,
        compile_trace=compile,
        graph_validator=validate_graph,
        graph_digest=graph_digest,
        executor=executor,
        run_static=static_adapter,
        run_property=property_adapter,
        run_differential=differential_adapter,
        evaluate_gates=evaluate_gates,
        execution_log=execution_log,
    ), registry


def banner(text: str) -> None:
    print(f"\n{'=' * 70}\n{text}\n{'=' * 70}")


def verdict_line(name: str, outcome: str, detail: str) -> None:
    print(f"[{outcome:^7}] {name}: {detail}")


def main_guard(module_name: str) -> None:
    if module_name != "__main__":
        return
    print(f"attack script must run as a script, not be imported ({module_name!r})",
          file=sys.stderr)
    sys.exit(2)
