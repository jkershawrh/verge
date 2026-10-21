"""Static validation orchestration → evidence records.

``run_static`` wraps an injected :class:`~verge.verification.GraphValidator`
(verge.ir.validate_graph in production) into an evidence record. It makes
**structural** claims only: verdict pass means "no structural validation
errors", nothing more. Behavioral correctness is out of scope by definition
and the claim_scope says so explicitly.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from verge.hashing import digest_json
from verge.verification.evidence import build_evidence

if TYPE_CHECKING:
    from verge.verification import GraphValidator

_MAX_FAILURE_EXAMPLES = 10

_PASS_HEAD = (
    "Structural validity only: the graph passed the injected structural "
    "validator and the opset pin (when given)."
)
_FAIL_HEAD = (
    "Structural validity check FAILED: the graph did not pass the injected "
    "structural validator and/or the opset pin (see failure_examples)."
)
_TAIL = (
    " No behavioral claims: this evidence does NOT establish that the graph "
    "computes anything correctly, satisfies any task acceptance property, or "
    "agrees with any reference implementation. Passing structural validation "
    "is a necessary precondition for execution, never evidence of behavioral "
    "correctness."
)


def run_static(
    graph: dict,
    *,
    graph_validator: GraphValidator,
    opset_version: str | None = None,
) -> dict:
    """Run structural validation and wrap it in a contract-valid evidence record.

    Args:
        graph: the computational graph under test.
        graph_validator: injected structural validator; returns error strings,
            empty list = valid (see the GraphValidator protocol).
        opset_version: when given, additionally pinned: the graph's own
            ``opset_version`` must equal it.

    Returns:
        an evidence record (kind "static", contract
        ``verge.verification-evidence``); verdict is pass iff the validator
        returned no errors, no opset mismatch was found, and the validator did
        not raise. A raising validator is recorded as a verification *error*
        (``outcome.errors == 1``), never a crash.
    """
    try:
        raw = graph_validator(graph)
        validator_errors = [str(error) for error in raw]
    except Exception as exc:  # contract says "report, don't raise"; be defensive
        return _validator_crash_record(graph, exc)

    opset_error = None
    if opset_version is not None and graph.get("opset_version") != opset_version:
        opset_error = (
            f"opset pin mismatch: graph opset_version "
            f"{graph.get('opset_version')!r} != pinned {opset_version!r}"
        )

    reasons = list(validator_errors)
    if opset_error is not None:
        reasons.append(opset_error)

    total_checks = 1 + (1 if opset_version is not None else 0)
    failed = (1 if validator_errors else 0) + (1 if opset_error else 0)
    verdict = "pass" if not reasons else "fail"

    return build_evidence(
        kind="static",
        verdict=verdict,
        capability_id=None,  # produced before registry admission
        graph_ref=digest_json(graph),
        cases={"count": 0, "seed": None},  # structural check: no input cases
        outcome={
            "passed": total_checks - failed,
            "failed": failed,
            "errors": 0,
            "failure_examples": [
                {"case": None, "reason": reason}
                for reason in reasons[:_MAX_FAILURE_EXAMPLES]
            ],
        },
        verifier_identity="verge.verification:static@1",
        verifier_kind="unit-test",
        independence_claim=(
            "In-process automated structural check; independent of the graph "
            "author, not independent of the VERGE platform code."
        ),
        claim_scope=(_PASS_HEAD if verdict == "pass" else _FAIL_HEAD) + _TAIL,
        artifacts=None,
        created_at=_now_iso(),
    )


def _validator_crash_record(graph: dict, exc: Exception) -> dict:
    reason = f"graph_validator raised {type(exc).__name__}: {exc}"
    return build_evidence(
        kind="static",
        verdict="fail",
        capability_id=None,
        graph_ref=digest_json(graph),
        cases={"count": 0, "seed": None},
        outcome={
            "passed": 0,
            "failed": 0,
            "errors": 1,
            "failure_examples": [{"case": None, "reason": reason}],
        },
        verifier_identity="verge.verification:static@1",
        verifier_kind="unit-test",
        independence_claim=(
            "In-process automated structural check; independent of the graph "
            "author, not independent of the VERGE platform code."
        ),
        claim_scope=(
            "Structural validity could NOT be established: the injected "
            "validator raised an exception, so no structural claim is made "
            "in either direction." + _TAIL
        ),
        artifacts=None,
        created_at=_now_iso(),
    )


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
