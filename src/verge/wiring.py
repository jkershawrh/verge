"""Integration factory: wire REAL components into the engine.

This is the only place where concrete implementations meet. Every component
is imported here and injected into VergeEngine; the engine itself never
imports IR/runtime/verification directly (D-009).

The authorization check is LEDGER-AUTHORITATIVE (D-010): a capability is
executable only when the promotion-ledger replay says 'authorized', so a
tampered manifest projection cannot resurrect a revoked capability.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class WiredEngine:
    engine: Any
    registry: Any
    root: Path


def build_engine(
    *,
    root: Path,
    backend: Any | None = None,
    execution_log: Path | None = None,
    policy_id: str = "policy:default@1",
    verify_n_cases: int = 50,
) -> WiredEngine:
    from verge.backends import make_alpha
    from verge.compiler import compile_trace
    from verge.engine import VergeEngine
    from verge.engine.projection import ledger_authoritative_status
    from verge.ir import graph_digest, validate_graph
    from verge.registry import CapabilityRegistry
    from verge.runtime import ExecutionLimits, execute_graph, list_ops, op_signature
    from verge.verification import (
        evaluate_gates,
        run_differential,
        run_property_tests,
        run_static,
    )

    registry = CapabilityRegistry(root)
    signatures = {op: op_signature(op) for op in list_ops()}

    def compile(trace: dict) -> dict:
        # Compile with real opset signatures: port/type validation at the door.
        return compile_trace(trace, opset_signatures=signatures)

    def executor(graph: dict, input_value: Any):
        return execute_graph(graph, input_value, ExecutionLimits())

    def authorization_check(capability_id: str) -> bool:
        return ledger_authoritative_status(registry, capability_id) == "authorized"

    engine = VergeEngine(
        registry=registry,
        backend=backend or make_alpha(),
        compile_trace=compile,
        graph_validator=validate_graph,
        graph_digest=graph_digest,
        executor=executor,
        run_static=run_static,
        run_property=run_property_tests,
        run_differential=run_differential,
        evaluate_gates=evaluate_gates,
        execution_log=execution_log,
        policy_id=policy_id,
        verify_n_cases=verify_n_cases,
        authorization_check=authorization_check,
    )
    return WiredEngine(engine=engine, registry=registry, root=root)
