"""Evidence-record construction — the CDD boundary for verification output.

Every record built here conforms to the versioned
``verge.verification-evidence`` contract and is content-addressed:
``evidence_id`` is the digest of the canonical record body (everything except
``evidence_id`` itself), which makes records tamper-evident — change any
field and :func:`evidence_digest` no longer matches ``evidence_id``.

Honesty boundary: runner *reports* legitimately carry report-only outcome
fields (``uncheckable_properties``, ``properties_total``,
``properties_checkable``, ``reason``) that the evidence contract's outcome
object forbids. :func:`contract_outcome` projects a report outcome onto the
contract-allowed fields; the honesty content those fields carry MUST be
preserved in ``claim_scope`` (the property runner already lists uncheckable
properties there). This projection never invents, drops or alters check
results — it only separates contract-shaped counts from report-level detail.
"""

from __future__ import annotations

from typing import Any

from verge.contracts import validate
from verge.hashing import digest_json

_CONTRACT_ID = "verge.verification-evidence"
_CONTRACT_OUTCOME_KEYS = ("passed", "failed", "errors", "failure_examples")


def build_evidence(
    *,
    kind: str,
    verdict: str,
    capability_id: str | None,
    graph_ref: str,
    cases: dict,
    outcome: dict,
    verifier_identity: str,
    verifier_kind: str,
    independence_claim: str,
    claim_scope: str,
    artifacts: list | None = None,
    created_at: str,
) -> dict:
    """Build a contract-valid, content-addressed evidence record.

    ``evidence_id`` is ``digest_json`` of the record without ``evidence_id``.
    The finished record is validated against ``verge.verification-evidence``
    and :class:`verge.contracts.ContractViolation` is raised on any
    nonconformance — an invalid evidence record must never exist, because
    downstream consumers (registry, gates) trust this shape.

    Args:
        kind: one of the contract kinds (static, type, property, differential,
            metamorphic, equivalence).
        verdict: "pass" | "fail".
        capability_id: 64-hex capability digest, or None before registry
            admission.
        graph_ref: 64-hex digest of the graph under test.
        cases: ``{"count": int, "seed": int | None, "generator": str?}``.
        outcome: contract-conforming outcome (use :func:`contract_outcome` to
            project a runner report outcome first).
        verifier_*: who ran the verification and the explicit independence
            claim (or its limits).
        claim_scope: REQUIRED honesty field — what this evidence establishes
            and what it does not.
        artifacts: optional ``[{"path", "sha256"}]``; None omits the key.
        created_at: RFC 3339 timestamp.
    """
    record: dict[str, Any] = {
        "capability_id": capability_id,
        "graph_ref": graph_ref,
        "kind": kind,
        "verdict": verdict,
        "cases": cases,
        "outcome": outcome,
        "verifier": {
            "identity": verifier_identity,
            "kind": verifier_kind,
            "independence_claim": independence_claim,
        },
        "claim_scope": claim_scope,
        "created_at": created_at,
    }
    if artifacts is not None:
        record["artifacts"] = artifacts
    record["evidence_id"] = digest_json(record)
    validate(record, _CONTRACT_ID)
    return record


def evidence_digest(evidence: dict) -> str:
    """Digest of an evidence record's body (everything except evidence_id).

    Compare against ``evidence["evidence_id"]`` for tamper detection.
    """
    return digest_json(
        {key: value for key, value in evidence.items() if key != "evidence_id"}
    )


def contract_outcome(outcome: dict) -> dict:
    """Project a runner report outcome onto contract-allowed fields.

    See module docstring: report-only keys are dropped here, so their honesty
    content must travel in ``claim_scope``.
    """
    return {key: outcome[key] for key in _CONTRACT_OUTCOME_KEYS if key in outcome}
