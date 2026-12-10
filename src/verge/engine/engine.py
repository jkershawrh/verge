"""The vertical-slice engine: L1→L9 orchestration.

All components are INJECTED (dependency injection): registry, backend,
compiler, validator, executor, verification functions. The engine owns only
the orchestration logic — the routing decision, the verification-before-
admission discipline, the qualification/authorization flow, cost accounting,
and negative-evidence retention.

Flow (ARCHITECTURE.md vertical slice):
1. Contract-validate the task (invalid → rejected, no LLM).
2. Classify via the cascade lane against authorized families.
3. Registry lane: exact signature match + authorized → execute (zero LLM).
4. Generative lane: solve → compile → verify (static+property+differential)
   → gates → admit candidate → qualify → authorize → execute the new
   capability for the originating task.
   Verification failure → negative evidence retained, nothing admitted.
5. Oracle-less verification (R-20): when no oracle exists for the task,
   the differential tier is skipped and only SUBMITTER-DECLARED
   acceptance remains — that is not authority, so the engine admits and
   qualifies but HOLDS authorization. The capability sits in `qualified`,
   execution is refused (authorized() is ledger-authoritative), and an
   admin promotes it explicitly (gateway `authorize_capability`) — or an
   operator opts into the old automatic path via
   ``auto_authorize_without_oracle`` / ``VERGE_AUTO_AUTHORIZE_WITHOUT_ORACLE``
   (an explicit trust decision, resolved by wiring).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from verge.cascade import classify_task
from verge.contracts import ContractViolation, validate
from verge.hashing import digest_json


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


#: The honest reason the engine reports when it holds an authorization
#: (R-20): it must name the gate — no oracle, so the differential tier
#: never ran, and the property tier checked only the submitter-declared
#: acceptance pair, which is evidence but not authority.
_AUTHORIZATION_HELD_REASON = (
    "authorization held: no verification oracle exists for this task, so "
    "the differential tier was skipped and only submitter-declared "
    "acceptance evidence remains — that is not authority (R-20). The "
    "capability is admitted and qualified, but execution is refused until "
    "an admin promotes it explicitly (authorize_capability), or until the "
    "operator opts into the old automatic path via "
    "auto_authorize_without_oracle / "
    "VERGE_AUTO_AUTHORIZE_WITHOUT_ORACLE=1 — an explicit trust decision."
)


@dataclass
class EngineResult:
    status: str  # "ok" | "error" | "rejected" | "held"
    output: Any = None
    lane: str | None = None
    capability_id: str | None = None
    created_capability: bool = False
    llm_calls: int = 0
    evidence_ids: list[str] = field(default_factory=list)
    error: str | None = None
    #: True when this submission's authorization decision was deliberately
    #: held (oracle-less verification, R-20) rather than policy-automatic.
    authorization_held: bool = False
    #: Names the gate that caused the hold (mirrored into ``error`` so
    #: every existing consumer of results sees the honest reason).
    authorization_hold_reason: str | None = None


class VergeEngine:
    def __init__(
        self,
        *,
        registry,
        backend,
        compile_trace: Callable,
        graph_validator: Callable,
        graph_digest: Callable,
        executor: Callable,
        run_static: Callable,
        run_property: Callable,
        run_differential: Callable,
        evaluate_gates: Callable,
        cost_ledger=None,
        execution_log: Path | None = None,
        policy_id: str = "policy:default@1",
        principal: str | None = None,
        verify_n_cases: int = 50,
        authorization_check: Callable[[str], bool] | None = None,
        selection_policy: Callable[[list], dict] | None = None,
        oracle_provider: Callable[[dict], Callable | None] | None = None,
        repair_rounds: int = 1,
        auto_authorize_without_oracle: bool = False,
    ):
        from verge.economics import CostLedger

        self._registry = registry
        self._backend = backend
        self._compile_trace = compile_trace
        self._graph_validator = graph_validator
        self._graph_digest = graph_digest
        self._executor = executor
        self._run_static = run_static
        self._run_property = run_property
        self._run_differential = run_differential
        self._evaluate_gates = evaluate_gates
        self.cost_ledger = cost_ledger or CostLedger()
        self._execution_log = execution_log
        self._policy_id = policy_id
        self._principal = principal or policy_id
        self._verify_n = verify_n_cases
        self._authorization_check = authorization_check
        self._selection_policy = selection_policy
        self._oracle_provider = oracle_provider
        self._repair_rounds = max(0, int(repair_rounds))
        # R-20 fail-closed default: when no oracle existed for a task (no
        # differential evidence), authorization is NOT policy-automatic.
        # The opt-in restores the pre-audit automatic path for operators
        # and experiments that consciously accept submitter-declared
        # acceptance as authority — a TRUST DECISION, never a default.
        # wiring resolves VERGE_AUTO_AUTHORIZE_WITHOUT_ORACLE into this
        # argument; the engine itself reads no environment.
        self._auto_authorize_without_oracle = bool(auto_authorize_without_oracle)
        self._authorized_families = self._bootstrap_authorized_families()

    def _oracle_for(self, task: dict):
        """Task-level ground truth for differential verification.

        Priority: injected oracle_provider (wiring supplies family/task
        references) → the backend's own reference when callable (simulated
        backends) → None (real models without an oracle: differential is
        skipped, property evidence still gates admission)."""
        provider = getattr(self, "_oracle_provider", None)
        if provider is not None:
            return provider(task)
        ref = getattr(self._backend, "reference", None)
        if callable(ref):
            return lambda inp: ref(task["task_type"], inp)
        return None

    @property
    def authorized_families(self) -> list[str]:
        """Sorted copy of the task-type families holding an authorized
        capability. Public, read-only — the gateway explanation surface
        reports this instead of reaching into engine-private state; a
        copy so callers can never mutate engine internals."""
        return sorted(self._authorized_families)

    def _reactivation_allowed(self, capability_id: str) -> bool:
        """Permanent revocation (content blacklist) blocks re-admission even
        after fresh verification (R-13). Fail CLOSED on unknown state."""
        checker = getattr(self._registry, "revocation_class", None)
        if checker is None:
            return True  # registry without revocation classes: advisory only
        try:
            return checker(capability_id) != "permanent"
        except Exception:
            return False

    def _bootstrap_authorized_families(self) -> set[str]:
        """Recover authorized families from the registry ledger.

        Persistence: a fresh engine on an existing registry must see existing
        authority — otherwise capabilities would be invisible to new engine
        instances (cross-backend transfer, restarts). Tolerates registries
        without a ledger (test fakes)."""
        families: set[str] = set()
        ledger = getattr(self._registry, "ledger", None)
        if ledger is None:
            return families
        status_by_cid: dict[str, str] = {}
        for record in ledger.iter_records():
            cid = record.get("capability_id")
            if cid is not None:
                status_by_cid[cid] = record.get("to_status", "")
        for cid, status in status_by_cid.items():
            if status != "authorized":
                continue
            manifest = self._registry.get(cid)
            if manifest is not None:
                families.add(manifest["task_signature"]["task_type"])
        return families

    def _is_authorized(self, capability_id: str) -> bool:
        """Authorization decision. When an authorization_check is injected
        (e.g. ledger-authoritative replay), it overrides the projection
        read — a tampered manifest can never resurrect a capability."""
        if self._authorization_check is not None:
            return self._authorization_check(capability_id)
        return self._registry.authorized(capability_id)

    # ------------------------------------------------------------------
    def submit(self, task: dict, *, now: str | None = None, seed: int = 0) -> EngineResult:
        now = now or _now_iso()
        try:
            validate(task, "verge.task")
        except ContractViolation as exc:
            return EngineResult(status="rejected", error=str(exc))
        task_id = task["task_id"]

        # Intake integrity (adversarial hardening): the payload must be
        # canonical-JSON representable (NaN/sets/huge ints are refused
        # cleanly, never raised) and must satisfy the task's own declared
        # input schema before any pipeline work happens.
        try:
            digest_json(task["input"])
        except (TypeError, ValueError) as exc:
            return EngineResult(
                status="rejected",
                error=f"input is not canonical-JSON: {exc}",
            )
        input_errors = _schema_errors(task["input"], task["input_schema"])
        if input_errors:
            return EngineResult(
                status="rejected",
                error=f"input violates its own declared schema: {input_errors[0]}",
            )

        # L2: classify against families we can already execute.
        t0 = time.monotonic()
        classification = classify_task(
            task, known_task_types=self._authorized_families
        )
        self._cost(task_id, "classify", time.monotonic() - t0)

        if classification.lane == "registry":
            result = self._try_registry(task, task_id, now)
            if result is not None:
                return result

        return self._generate(task, task_id, now, seed)

    # ------------------------------------------------------------------
    def _try_registry(self, task: dict, task_id: str, now: str) -> EngineResult | None:
        t0 = time.monotonic()
        matches = self._registry.find_by_signature(
            task["task_type"], task["input_schema"], task["output_schema"]
        )
        authorized = sorted(
            (m for m in matches if self._is_authorized(m["capability_id"])),
            key=lambda m: m["capability_id"],
        )
        self._cost(task_id, "lookup", time.monotonic() - t0)
        if not authorized:
            return None  # signature miss (or nothing authorized) → generative

        capability = (
            self._selection_policy(authorized)
            if self._selection_policy is not None
            else authorized[0]
        )
        return self._execute_capability(capability, task, task_id, now, lane="registry")

    def _execute_capability(
        self, capability: dict, task: dict, task_id: str, now: str, *, lane: str
    ) -> EngineResult:
        graph = self._registry.get_graph(capability["implementation"]["graph_ref"])
        if graph is None:
            return EngineResult(
                status="error",
                lane=lane,
                capability_id=capability["capability_id"],
                error="graph not found in registry store",
            )
        t0 = time.monotonic()
        outcome = self._executor(graph, task["input"])
        duration_ms = (time.monotonic() - t0) * 1000.0
        self._cost(
            task_id, "execute", duration_ms / 1000.0,
            status=outcome.status,
        )
        self._log_execution(capability, task, outcome, duration_ms, now)
        if outcome.status != "ok":
            return EngineResult(
                status="error", lane=lane,
                capability_id=capability["capability_id"],
                error=outcome.error or "execution failed",
            )
        # Output contract check — a verified capability must still satisfy
        # the task's declared output schema (drift defense).
        errors = _schema_errors(outcome.output, task["output_schema"])
        if errors:
            return EngineResult(
                status="error", lane=lane,
                capability_id=capability["capability_id"],
                error=f"output schema violation: {errors[0]}",
            )
        return EngineResult(
            status="ok", output=outcome.output, lane=lane,
            capability_id=capability["capability_id"],
        )

    # ------------------------------------------------------------------
    def _generate(self, task: dict, task_id: str, now: str, seed: int) -> EngineResult:
        # L4: backend proposes a solution (the only LLM call).
        t0 = time.monotonic()
        try:
            trace = self._backend.solve(task, seed=seed, now=now)
        except NotImplementedError as exc:
            return EngineResult(status="error", lane="generative", error=str(exc))
        solve_s = time.monotonic() - t0
        self._cost(
            task_id, "llm_solve", solve_s,
            llm_calls=trace["cost"]["llm_calls"],
            llm_tokens_in=trace["cost"]["llm_tokens_in"],
            llm_tokens_out=trace["cost"]["llm_tokens_out"],
        )

        # Bounded repair loop (E10 finding): compile and verification
        # failures feed back to the proposer for up to `repair_rounds`
        # re-solves. Backends without a repair() method get one attempt
        # (previous behavior).
        repairs = 0
        can_repair = callable(getattr(self._backend, "repair", None))
        max_repairs = self._repair_rounds if can_repair else 0

        while True:
            # L5: compile the trace into a canonical graph.
            t0 = time.monotonic()
            try:
                graph = self._compile_trace(trace)
            except ValueError as exc:
                self._cost(task_id, "compile", time.monotonic() - t0)
                if repairs >= max_repairs:
                    return EngineResult(
                        status="error", lane="generative",
                        llm_calls=1 + repairs,
                        error=f"compile failed: {exc}",
                    )
                feedback = [f"compile failed: {exc}"]
            else:
                graph_dig = self._graph_digest(graph)
                self._cost(task_id, "compile", time.monotonic() - t0)

                # L6: verification (static + property + differential when
                # an oracle exists).
                t0 = time.monotonic()
                evidences, gates = self._verify_candidate(
                    graph, task, seed, now
                )
                self._cost(task_id, "verify", time.monotonic() - t0)

                if gates["ok"]:
                    break
                if repairs >= max_repairs:
                    # Negative evidence is retained; nothing is admitted.
                    for ev in evidences:
                        self._registry.record_evidence(ev)
                    reasons = "; ".join(
                        f"{u['gate']}: {u['reason']}"
                        for u in gates["unsatisfied"]
                    )
                    return EngineResult(
                        status="error", lane="generative",
                        llm_calls=1 + repairs,
                        evidence_ids=[e["evidence_id"] for e in evidences],
                        error=f"verification gates failed: {reasons}",
                    )
                feedback = [
                    f"{u['gate']}: {u['reason']}"
                    for u in gates["unsatisfied"]
                ]

            # One bounded repair round with the rejection feedback.
            repairs += 1
            trace = self._backend.repair(
                task, trace, feedback, seed=seed, now=now
            )
            self._cost(
                task_id, "llm_repair", 0.0,
                llm_calls=trace["cost"]["llm_calls"],
                llm_tokens_in=trace["cost"]["llm_tokens_in"],
                llm_tokens_out=trace["cost"]["llm_tokens_out"],
            )

        # L3/L7/L9: admit → (reactivate if previously revoked) → qualify →
        # authorize. Revoked identical content is NOT silently resurrected:
        # it reactivates only because fresh verification just passed, and the
        # reactivation is a ledger-recorded promotion with its own reason.
        # Registry refusals (permanent-revocation blacklist, illegal
        # transitions) degrade to clean error results, never exceptions.
        manifest = self._build_manifest(task, trace, graph, graph_dig, evidences, now)
        evidence_ids = [e["evidence_id"] for e in evidences]
        # How the engine learns the differential tier never ran: the
        # verified evidence carries no differential record — the only way
        # that happens is that NO oracle existed for this task
        # (``_oracle_for`` returned None in ``_verify_candidate``).
        differential_ran = any(
            e.get("kind") == "differential" for e in evidences
        )
        try:
            capability_id = self._registry.admit(manifest, graph, evidences)

            current_status = (
                (self._registry.get(capability_id) or {})
                .get("authority", {})
                .get("status")
            )
            if current_status == "revoked":
                if not self._reactivation_allowed(capability_id):
                    return EngineResult(
                        status="error",
                        lane="generative",
                        # The refusal fires AFTER the repair loop may have
                        # spent backend calls; both the solve and any
                        # repairs ran and must be counted (audit: refusal
                        # paths understated the cost-per-task meter).
                        llm_calls=1 + repairs,
                        evidence_ids=evidence_ids,
                        error=(
                            "permanent revocation: identical content is "
                            "blacklisted and cannot be re-admitted (R-13)"
                        ),
                    )
                reactivate = self._promotion(
                    capability_id, "reactivate", "revoked", "candidate",
                    evidence_ids, gates["satisfied"],
                    "Identical content re-derived and re-verified after "
                    "revocation; reactivated under fresh verification evidence.",
                    now,
                )
                self._registry.update_authority(reactivate)
                current_status = "candidate"

            if current_status == "candidate":
                qualify = self._promotion(
                    capability_id, "qualify", "candidate", "qualified",
                    evidence_ids, gates["satisfied"],
                    "All default-policy verification gates satisfied.", now,
                )
                self._registry.update_authority(qualify)
                current_status = "qualified"
            # An idempotent re-derivation of an already-qualified
            # capability (reachable now that oracle-less content is HELD
            # at qualified, R-20) appends no second qualify record; an
            # already-authorized (or expired) one falls through to the
            # authorize attempt below, whose legality the registry's
            # legal-transition table decides.

            if (
                not differential_ran
                and not self._auto_authorize_without_oracle
                and current_status == "qualified"
            ):
                # R-20 fail-closed hold: admit + qualify happened, but the
                # property tier checked only the SUBMITTER-DECLARED
                # acceptance pair — without an oracle there is no
                # independent differential evidence, and submitter-declared
                # acceptance is not authority. The capability sits in
                # `qualified`; execution is refused (authorized() is
                # ledger-authoritative). This also blocks the F11
                # auto-resurrect of advisively-revoked oracle-less content.
                return EngineResult(
                    status="held",
                    lane="generative",
                    capability_id=capability_id,
                    created_capability=True,
                    llm_calls=1 + repairs,
                    evidence_ids=evidence_ids,
                    error=_AUTHORIZATION_HELD_REASON,
                    authorization_held=True,
                    authorization_hold_reason=_AUTHORIZATION_HELD_REASON,
                )

            authorize = self._promotion(
                capability_id, "authorize", "qualified", "authorized",
                evidence_ids, gates["satisfied"],
                "Policy-automatic authorization after passing gates.", now,
            )
            self._registry.update_authority(authorize)
        except ValueError as exc:
            return EngineResult(
                # Refusals after the repair loop count every backend
                # call that actually ran: solve + repairs (audit fix —
                # this path hardcoded llm_calls=1).
                status="error", lane="generative", llm_calls=1 + repairs,
                evidence_ids=evidence_ids, error=str(exc),
            )
        self._authorized_families.add(task["task_type"])

        # The originating task completes via the capability it just created.
        capability = self._registry.get(capability_id)
        result = self._execute_capability(
            capability, task, task_id, now, lane="generative"
        )
        result.llm_calls = 1 + repairs
        result.created_capability = True
        result.evidence_ids = evidence_ids
        return result

    # ------------------------------------------------------------------
    def _verify_candidate(
        self, graph: dict, task: dict, seed: int, now: str
    ) -> tuple[list, dict]:
        """Static + property + (when an oracle exists) differential
        verification, gated by the policy."""
        static_ev = self._run_static(
            graph=graph, graph_validator=self._graph_validator, now=now
        )
        property_ev = self._run_property(
            graph=graph, task=task, executor=self._executor,
            n_generated=self._verify_n, seed=seed, now=now,
        )
        oracle = self._oracle_for(task)
        if oracle is not None:
            differential_ev = self._run_differential(
                graph=graph, reference=oracle, task=task,
                executor=self._executor, n_cases=self._verify_n, seed=seed,
                now=now,
            )
            evidences = [static_ev, property_ev, differential_ev]
        else:
            evidences = [static_ev, property_ev]
        gates = self._evaluate_gates(evidences)
        return evidences, gates

    def _build_manifest(
        self, task: dict, trace: dict, graph: dict, graph_dig: str,
        evidences: list[dict], now: str,
    ) -> dict:
        body = {
            "version": 1,
            "name": f"compiled:{task['task_type']}",
            "task_signature": {
                "task_type": task["task_type"],
                "input_schema_digest": digest_json(task["input_schema"]),
                "output_schema_digest": digest_json(task["output_schema"]),
            },
            "input_schema": task["input_schema"],
            "output_schema": task["output_schema"],
            # Optional evaluation-card reference (Phase 2): a locator the
            # registry's promotion gate validates — never card content.
            **(
                {"evaluation_card": task["evaluation_card"]}
                if task.get("evaluation_card") is not None else {}
            ),
            "semantics": {
                "description": (
                    f"Compiled from {trace['model']['identity']} trace for "
                    f"{task['task_type']}."
                ),
                "preconditions": [
                    f"input satisfies the input schema of {task['task_type']}"
                ],
                "postconditions": [
                    p["description"] for p in task["acceptance"]["properties"]
                ]
                or ["output satisfies the declared output schema"],
            },
            "dependencies": [],
            "permissions": {
                "side_effects": "none", "network": False, "filesystem": False,
            },
            "implementation": {
                "kind": "graph",
                "graph_ref": graph_dig,
                "opset_version": graph["opset_version"],
                "implementation_digest": graph_dig,
            },
            "verification": [
                {
                    "evidence_id": e["evidence_id"],
                    "kind": e["kind"],
                    "verdict": e["verdict"],
                    "recorded_at": e["created_at"],
                }
                for e in evidences
            ],
            "performance_profile": None,
            "authority": {"status": "candidate", "promotion_events": []},
            "provenance": {
                "created_by": trace["model"]["identity"],
                "created_at": now,
                "trace_ref": trace["trace_id"],
                "experiment_id": None,
            },
        }
        return {"capability_id": digest_json(body), **body}

    def _promotion(
        self, capability_id: str, event_type: str, from_status: str,
        to_status: str, evidence_ids: list[str], satisfied_gates: list[str],
        reason: str, now: str,
    ) -> dict:
        evidence = {
            "evidence_ids": evidence_ids,
            "policy_id": self._policy_id,
            "satisfied_gates": satisfied_gates,
        }
        if event_type == "qualify":
            # Phase 2 pilot transparency: the qualify record carries the
            # registry's honest evaluation-card state (required / present /
            # structurally-valid / verified) so the ledger shows what the
            # qualification rested on. Registries without card support
            # (test fakes) omit the field — backward compatible.
            card_state = self._evaluation_card_state(capability_id)
            if card_state is not None:
                evidence["evaluation_card"] = card_state
        body = {
            "capability_id": capability_id,
            "event_type": event_type,
            "from_status": from_status,
            "to_status": to_status,
            "evidence": evidence,
            "reason": reason,
            "authority": {
                "principal": self._principal,
                "method": "policy-automatic",
            },
            "recorded_at": now,
        }
        return {"record_id": digest_json(body), **body}

    def _evaluation_card_state(self, capability_id: str) -> dict | None:
        """The registry's honest evaluation-card state for promotion
        evidence; None when the registry does not support cards (test
        fakes) — the evidence field is then omitted."""
        state_of = getattr(self._registry, "evaluation_card_state", None)
        if state_of is None:
            return None
        return state_of(capability_id)

    def _log_execution(
        self, capability: dict, task: dict, outcome, duration_ms: float, now: str
    ) -> None:
        if self._execution_log is None:
            return
        body = {
            "capability_id": capability["capability_id"],
            "graph_ref": capability["implementation"]["graph_ref"],
            "task_digest": digest_json(task),
            "input_digest": digest_json(task["input"]),
            "output_digest": (
                digest_json(outcome.output) if outcome.status == "ok" else None
            ),
            "status": outcome.status,
            "error": getattr(outcome, "error", None),
            "duration_ms": duration_ms,
            "cost": {
                "llm_calls": 0,
                "llm_tokens_in": 0,
                "llm_tokens_out": 0,
                "cpu_ms": duration_ms,
            },
            "runtime": {
                "backend": "injected-executor",
                "opset_version": capability["implementation"]["opset_version"],
                "limits": {},
            },
            "executed_at": now,
        }
        record = {"execution_id": digest_json(body), **body}
        try:
            validate(record, "verge.execution-record")
        except ContractViolation:
            return  # never let telemetry break execution
        with open(self._execution_log, "a") as fh:
            fh.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")

    def _cost(self, task_id: str, component: str, duration_s: float, **kw) -> None:
        self.cost_ledger.record(task_id, component, duration_ms=duration_s * 1000.0, **kw)


def _schema_errors(instance: Any, schema: dict) -> list[str]:
    from jsonschema import Draft202012Validator

    errors = sorted(
        Draft202012Validator(schema).iter_errors(instance),
        key=lambda e: list(map(str, e.absolute_path)),
    )
    return [e.message for e in errors]
