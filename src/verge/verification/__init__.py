"""verge.verification — the empirical verification engine.

Orchestrates static validation, property testing and differential testing
against INJECTED dependencies, and constructs evidence records that conform
to the ``verge.verification-evidence`` contract.

Dependency injection (by design): this package must work while
``verge.ir.validate_graph`` and ``verge.runtime.execute_graph`` are still
being built elsewhere. Every function that needs graph validation or
execution takes them as injected callables matching the :class:`GraphValidator`
and :class:`Executor` protocols below. The engine layer wires the real
implementations later; nothing here imports them.

Honesty posture (AGENTS.md: never confuse passing tests with formal
correctness):
- every claim_scope states precisely what the evidence does and does NOT
  establish
- uncheckable acceptance properties are listed, never counted as passed
- vacuous acceptance (nothing machine-checkable) can never yield a pass
- differential agreement is reported as empirical confidence, never as
  equivalence proof
- "errors" counts verification-machinery failures; "failed" counts failures
  of the artifact under test
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from verge.hashing import canonical_json

__all__ = [
    "GraphValidator",
    "Executor",
    "normalize_execution_result",
    "json_equal",
    "preview_json",
    "run_static",
    "generate_cases",
    "run_property_tests",
    "run_differential",
    "build_evidence",
    "evidence_digest",
    "contract_outcome",
    "evaluate_gates",
    "DEFAULT_POLICY",
]


@runtime_checkable
class GraphValidator(Protocol):
    """Injected dependency: structural graph validator.

    The real implementation is ``verge.ir.validate_graph``; this package must
    not import it (it may not exist yet), so it is injected by the caller.

    Contract:
    - ``__call__(graph: dict) -> list[str]``
    - returns a list of human-readable error strings; an EMPTY list means the
      graph is structurally valid
    - must not raise on malformed graphs — report errors in the list instead;
      if it raises anyway, callers record it as a verification error and never
      crash
    - covers structural validity only: IR schema conformance, port/type
      checking against the pinned opset, acyclicity, binding reachability
    """

    def __call__(self, graph: dict) -> list[str]: ...


@runtime_checkable
class Executor(Protocol):
    """Injected dependency: graph executor.

    The real implementation is ``verge.runtime.execute_graph``; injected by
    the caller for the same dependency-injection reason.

    Contract:
    - ``__call__(graph: dict, task_input: Any) -> execution result``
    - MUST NOT raise; every failure mode is reported through the result
    - the result is an object with attributes:
      - ``status``:  ``"ok"`` | ``"error"`` | ``"timeout"``
      - ``output``:  the graph output when status is ``"ok"``, else None
      - ``error``:   human-readable failure description when status is not
        ``"ok"``, else None
      (``verge.runtime.execute_graph`` returns exactly this shape:
      ``ExecutionOutcome(status, output, error, node_evaluations,
      duration_ms)`` — extra attributes are fine; only status/output/error
      are read)
    - results may also be supplied as a dict with those keys or a
      ``(status, output, error)`` tuple; see
      :func:`normalize_execution_result`
    """

    def __call__(self, graph: dict, task_input: Any) -> Any: ...


def normalize_execution_result(result: Any) -> tuple[str, Any, str | None]:
    """Normalize an executor return value to ``(status, output, error)``.

    Accepted forms (in order):
    - object with ``status``/``output``/``error`` attributes (the documented
      Executor contract)
    - dict with ``status``/``output``/``error`` keys
    - ``(status, output, error)`` tuple

    Anything else — including unknown status values — is normalized to
    ``("error", None, reason)``: an executor-contract violation is recorded as
    a verification error, never guessed at.
    """
    if isinstance(result, dict) and "status" in result:
        status = result.get("status")
        output = result.get("output")
        error = result.get("error")
    elif isinstance(result, tuple) and len(result) == 3:
        status, output, error = result
    elif hasattr(result, "status"):
        status = result.status
        output = getattr(result, "output", None)
        error = getattr(result, "error", None)
    else:
        return (
            "error",
            None,
            f"executor returned unrecognized result of type "
            f"{type(result).__name__!r}; expected an object with "
            f"status/output/error attributes",
        )
    if status not in ("ok", "error", "timeout"):
        return ("error", None, f"executor returned unknown status: {status!r}")
    return (status, output, error)


def json_equal(left: Any, right: Any) -> bool:
    """JSON deep-equality, type-sensitive.

    Python ``==`` is not JSON equality: ``True == 1`` and ``1 == 1.0`` hold in
    Python but ``1`` and ``1.0`` are distinct canonical JSON values in VERGE
    content addressing (see verge.hashing). Verification comparisons must be
    equally strict.
    """
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            json_equal(left[key], right[key]) for key in left
        )
    if isinstance(left, list):
        return len(left) == len(right) and all(
            json_equal(a, b) for a, b in zip(left, right)
        )
    return left == right


def preview_json(value: Any, limit: int = 160) -> str:
    """Bounded, human-readable preview of a JSON value for failure reasons.

    Evidence records must stay small; failure reasons carry previews, not full
    payloads. Falls back to ``repr`` for values that are not JSON-serializable.
    """
    try:
        text = canonical_json(value)
    except (TypeError, ValueError):
        text = repr(value)
    if len(text) > limit:
        text = text[: limit - 3] + "..."
    return text


# Convenience re-exports, imported at the END of the package init on purpose:
# the submodules below import the protocols/helpers defined above from this
# (partially initialized) package module, which is safe only because every
# name they need is already bound at this point.
from verge.verification.generators import generate_cases  # noqa: E402
from verge.verification.evidence import (  # noqa: E402
    build_evidence,
    contract_outcome,
    evidence_digest,
)
from verge.verification.static import run_static  # noqa: E402
from verge.verification.properties import run_property_tests  # noqa: E402
from verge.verification.differential import run_differential  # noqa: E402
from verge.verification.gates import DEFAULT_POLICY, evaluate_gates  # noqa: E402
