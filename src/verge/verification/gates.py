"""Policy gate evaluation over collected evidence records.

A gate is a policy entry for an evidence kind (static, property,
differential, ...). :func:`evaluate_gates` checks the evidence list against
the policy and reports satisfied / unsatisfied / not-gated gates plus an
overall ``ok``.

Semantics (per gated kind — a kind that appears in the policy):
- required and no evidence of that kind → unsatisfied ("missing")
- any evidence with verdict "fail" → unsatisfied (negative evidence is never
  ignored, even for non-required kinds)
- any evidence whose ``outcome.failed`` exceeds the policy's ``max_failed``
  → unsatisfied (catches contract-valid but internally inconsistent records,
  e.g. verdict "pass" with failed=2)
- if the kind's rule sets ``min_cases``: at least one non-failing evidence
  must have ``cases.count >= min_cases``
- otherwise (evidence present, all passing, no bar unmet) → satisfied

A non-required kind with NO evidence is neither satisfied nor unsatisfied —
absence of optional evidence is not an achievement and is not listed.
Evidence kinds not named in the policy are ignored and recorded in
``not_gated``.
"""

from __future__ import annotations

import copy
from typing import Any

DEFAULT_POLICY: dict[str, Any] = {
    "static": {"required": True},
    "property": {"required": True, "min_cases": 30},
    "differential": {"required": False},
    "max_failed": 0,
}


def evaluate_gates(evidences: list[dict], policy: dict | None = None) -> dict:
    """Evaluate policy gates over evidence records.

    Args:
        evidences: evidence records (contract ``verge.verification-evidence``
            shaped; read defensively).
        policy: policy dict like :data:`DEFAULT_POLICY`; None uses (a copy of)
            the default. Never mutated.

    Returns:
        ``{"satisfied": [gate names], "unsatisfied": [{"gate", "reason"}],
        "not_gated": [kind names], "ok": bool}`` — ``ok`` is True iff no gate
        is unsatisfied.
    """
    active = copy.deepcopy(policy) if policy is not None else copy.deepcopy(DEFAULT_POLICY)
    max_failed = active.get("max_failed", 0)
    gated_kinds = [kind for kind in active if kind != "max_failed"]

    satisfied: list[str] = []
    unsatisfied: list[dict] = []

    for kind in gated_kinds:
        rule = active[kind] if isinstance(active[kind], dict) else {}
        required = bool(rule.get("required", False))
        min_cases = rule.get("min_cases")
        kind_evidences = [
            evidence
            for evidence in evidences
            if isinstance(evidence, dict) and evidence.get("kind") == kind
        ]

        if not kind_evidences:
            if required:
                unsatisfied.append(
                    {"gate": kind, "reason": f"required {kind} evidence missing"}
                )
            continue

        failed_verdicts = [e for e in kind_evidences if e.get("verdict") == "fail"]
        if failed_verdicts:
            unsatisfied.append(
                {
                    "gate": kind,
                    "reason": (
                        f"negative evidence: {len(failed_verdicts)} {kind} "
                        f"evidence record(s) with verdict fail"
                    ),
                }
            )
            continue

        over_limit = [
            e
            for e in kind_evidences
            if e.get("outcome", {}).get("failed", 0) > max_failed
        ]
        if over_limit:
            unsatisfied.append(
                {
                    "gate": kind,
                    "reason": (
                        f"outcome.failed exceeds max_failed={max_failed} in "
                        f"{len(over_limit)} {kind} evidence record(s)"
                    ),
                }
            )
            continue

        if min_cases is not None:
            best = max(e.get("cases", {}).get("count", 0) for e in kind_evidences)
            if best < min_cases:
                unsatisfied.append(
                    {
                        "gate": kind,
                        "reason": (
                            f"insufficient cases: best {kind} evidence has "
                            f"{best} cases, policy requires >= {min_cases}"
                        ),
                    }
                )
                continue

        satisfied.append(kind)

    not_gated: list[str] = []
    for evidence in evidences:
        kind = evidence.get("kind") if isinstance(evidence, dict) else None
        if isinstance(kind, str) and kind not in active and kind not in not_gated:
            not_gated.append(kind)
    not_gated.sort()

    return {
        "satisfied": satisfied,
        "unsatisfied": unsatisfied,
        "not_gated": not_gated,
        "ok": not unsatisfied,
    }
