"""Integration factory: wire REAL components into the engine.

This is the only place where concrete implementations meet. Every component
is imported here and injected into VergeEngine; the engine itself never
imports IR/runtime/verification directly (D-009).

Adapters in this module reconcile the verification engine's REPORT/EVIDENCE
distinction (Agent D design decision 2): ``run_static`` returns a full
evidence record; the property/differential runners return reports carrying
``uncheckable_properties`` etc., which the evidence contract forbids. The
wrappers below convert reports to contract-valid evidence records via
``build_evidence`` + ``contract_outcome``, and restamp ``created_at`` with
the engine-provided ``now`` so content-addressed ids stay deterministic for
fixed inputs.

The authorization check is LEDGER-AUTHORITATIVE (D-010): a capability is
executable only when the promotion-ledger replay says 'authorized', so a
tampered manifest projection cannot resurrect a revoked capability.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from verge.hashing import digest_json


@dataclass
class WiredEngine:
    engine: Any
    registry: Any
    root: Path


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _to_evidence(report: dict, *, created_at: str) -> dict:
    """Convert a verification RUNNER REPORT into a contract-valid evidence
    record. The report's honesty content (uncheckable properties, scope
    limits) travels in its claim_scope, which is preserved verbatim."""
    from verge.verification import build_evidence, contract_outcome

    return build_evidence(
        kind=report["kind"],
        verdict=report["verdict"],
        capability_id=None,
        graph_ref=report["graph_ref"],
        cases=report["cases"],
        outcome=contract_outcome(report["outcome"]),
        verifier_identity="verge.wiring:verification-adapter",
        verifier_kind="unit-test",
        independence_claim=(
            "Verification runners are injected modules, independent of the "
            "graph author and the backend, but run in the same process as "
            "the VERGE platform code."
        ),
        claim_scope=report["claim_scope"],
        created_at=created_at,
    )


def _restamp(record: dict, now: str | None) -> dict:
    """Restamp an evidence record's created_at deterministically and
    recompute its content-addressed evidence_id."""
    if now is None:
        return record
    body = {k: v for k, v in record.items() if k != "evidence_id"}
    body["created_at"] = now
    return {"evidence_id": digest_json(body), **body}


def _require_evaluation_cards_from_env() -> bool:
    """Pilot flag (default False): VERGE_REQUIRE_EVALUATION_CARDS in
    {'1', 'true', 'yes', 'on'} (case-insensitive) makes the promotion
    lifecycle require evaluation cards for qualification."""
    return os.environ.get(
        "VERGE_REQUIRE_EVALUATION_CARDS", ""
    ).strip().lower() in ("1", "true", "yes", "on")


def build_engine(
    *,
    root: Path,
    backend: Any | None = None,
    execution_log: Path | None = None,
    policy_id: str = "policy:default@1",
    verify_n_cases: int = 50,
    selection_policy: Any | None = None,
    require_evaluation_cards: bool | None = None,
    repair_rounds: int | None = None,
) -> WiredEngine:
    from verge.backends import make_alpha
    from verge.backends.families import FAMILIES
    from verge.compiler import compile_trace
    from verge.engine import VergeEngine
    from verge.engine.projection import ledger_authoritative_status
    from verge.ir import graph_digest, validate_graph
    from verge.registry import CapabilityRegistry
    from verge.runtime import ExecutionLimits, execute_graph, list_ops, op_signature
    from verge.runtime.opset import OPSET_VERSION
    from verge.verification import (
        contract_outcome,
        build_evidence,
        evaluate_gates,
        generate_cases,
        run_differential,
        run_property_tests,
        run_static,
    )
    from verge.verification.adversarial import adversarial_cases

    registry = CapabilityRegistry(
        root,
        require_evaluation_cards=(
            _require_evaluation_cards_from_env()
            if require_evaluation_cards is None
            else require_evaluation_cards
        ),
    )
    signatures = {op: op_signature(op) for op in list_ops()}

    def compile(trace: dict) -> dict:
        # Compile with real opset signatures: port/type validation at the door.
        return compile_trace(trace, opset_signatures=signatures)

    def executor(graph: dict, input_value: Any):
        return execute_graph(graph, input_value, ExecutionLimits())

    def authorization_check(capability_id: str) -> bool:
        return ledger_authoritative_status(registry, capability_id) == "authorized"

    def static_adapter(graph: dict, *, graph_validator, now: str | None = None) -> dict:
        record = run_static(
            graph=graph, graph_validator=graph_validator, opset_version=OPSET_VERSION
        )
        return _restamp(record, now)

    def property_adapter(
        graph: dict, *, task: dict, executor, n_generated: int, seed: int,
        now: str | None = None,
    ) -> dict:
        # Seeded distribution PLUS adversarial cases (R-17): the property
        # run must cover inputs hostile to the seeded generator's fixed
        # distribution (boundary lengths, unicode, empties, extremes).
        seeded = generate_cases(
            input_schema=task["input_schema"],
            declared_cases=task["acceptance"]["test_cases"],
            n=n_generated, seed=seed,
        )
        adv = adversarial_cases(
            task["input_schema"], task["acceptance"]["test_cases"]
        )
        report = run_property_tests(
            graph=graph, task=task, executor=executor,
            generator_cases=seeded + adv,
        )
        return _to_evidence(report, created_at=now or _now_iso())

    def differential_adapter(
        graph: dict, *, reference, task: dict, executor, n_cases: int, seed: int,
        now: str | None = None,
    ) -> dict:
        # Adversarial cases join the differential pool as declared cases
        # with oracle-computed expectations (R-17): a graph that is correct
        # on-distribution but wrong beyond it fails here.
        adv = adversarial_cases(
            task["input_schema"], task["acceptance"]["test_cases"]
        )
        extra = [
            {"name": c["name"], "input": c["input"],
             "expected": reference(c["input"])}
            for c in adv
        ]
        augmented = dict(task)
        augmented["acceptance"] = {
            **task["acceptance"],
            "test_cases": task["acceptance"]["test_cases"] + extra,
        }
        report = run_differential(
            graph=graph, reference=reference, task=augmented,
            executor=executor, n_cases=n_cases, seed=seed,
        )
        return _to_evidence(report, created_at=now or _now_iso())

    def oracle_provider(task: dict):
        """Task-level ground truth: the family reference for known task
        types (the task spec, never the proposer), else the backend's own
        reference when it has one, else None (differential skipped)."""
        fam = FAMILIES.get(task["task_type"])
        if fam is not None:
            return lambda inp: fam["reference"](inp)
        ref = getattr(backend, "reference", None)
        if callable(ref):
            return lambda inp: ref(task["task_type"], inp)
        return None

    engine = VergeEngine(
        registry=registry,
        backend=backend or make_alpha(),
        compile_trace=compile,
        graph_validator=validate_graph,
        graph_digest=graph_digest,
        executor=executor,
        run_static=static_adapter,
        run_property=property_adapter,
        run_differential=differential_adapter,
        evaluate_gates=evaluate_gates,
        execution_log=execution_log,
        policy_id=policy_id,
        verify_n_cases=verify_n_cases,
        authorization_check=authorization_check,
        selection_policy=selection_policy,
        oracle_provider=oracle_provider,
        # None → the engine's default (1, the E10 bounded-repair finding);
        # env-configurable via VERGE_REPAIR_ROUNDS for pilot iteration on
        # multi-boundary rules (found live: one repair round did not
        # converge a four-boundary PR-classification rule).
        repair_rounds=(
            repair_rounds
            if repair_rounds is not None
            else int(os.environ.get("VERGE_REPAIR_ROUNDS", "1"))
        ),
    )
    return WiredEngine(engine=engine, registry=registry, root=root)
