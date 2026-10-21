"""Advisory semantic candidate retrieval for the capability registry.

Semantic similarity is NEVER proof of equivalence (AGENTS.md
non-negotiable). Everything in this module produces an advisory ranking
only: exact equivalence is decided exclusively by task_signature digests
via ``CapabilityRegistry.find_by_signature``, never by these scores.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator

from verge.registry.store import CapabilityRegistry

_TOKEN_RE = re.compile(r"[a-z0-9_]+")


def _word_tokens(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(text.lower()))


def _task_type_tokens(task_type: str) -> set[str]:
    return {token for token in task_type.lower().split(".") if token}


def _iter_manifests(registry: CapabilityRegistry) -> Iterator[dict]:
    directory = registry.capabilities_dir
    if not directory.is_dir():
        return
    for path in sorted(directory.glob("*.json")):
        yield json.loads(path.read_text(encoding="utf-8"))


def semantic_candidates(
    registry: CapabilityRegistry,
    task_type: str,
    description: str,
    limit: int = 5,
) -> list[tuple[dict, float]]:
    """Advisory ranking of registry capabilities for a task.

    NEVER proof of equivalence: these scores are a retrieval hint for the
    discovery stage only. A high score confers no authority and no
    equivalence claim; use ``registry.find_by_signature`` for the exact
    task_signature digest match, and the promotion ledger for authority.

    Scoring: the query token set is the task_type split on ``"."`` plus
    word tokens of ``description``; the target token set is the manifest's
    task_type tokens plus its name and semantics.description tokens, all
    lowercased. Score is the Jaccard overlap of the two sets. Returns
    ``(manifest, score)`` sorted by score descending (capability_id as the
    deterministic tie-break), capped at ``limit``; zero-score candidates
    are omitted.
    """
    query = _task_type_tokens(task_type) | _word_tokens(description or "")
    scored: list[tuple[dict, float]] = []
    for manifest in _iter_manifests(registry):
        target = (
            _task_type_tokens(manifest["task_signature"]["task_type"])
            | _word_tokens(manifest.get("name", ""))
            | _word_tokens(manifest.get("semantics", {}).get("description", ""))
        )
        union = query | target
        score = (len(query & target) / len(union)) if union else 0.0
        if score > 0.0:
            scored.append((manifest, score))
    scored.sort(key=lambda entry: (-entry[1], entry[0]["capability_id"]))
    return scored[:limit]
