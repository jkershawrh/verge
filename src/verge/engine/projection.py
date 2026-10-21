"""Ledger-authoritative authority state (D-010).

The promotion ledger is the source of truth for capability authority;
capability manifests are rebuildable projections. These helpers replay the
ledger rather than trusting the projection, so a tampered manifest can never
resurrect a revoked capability.
"""

from __future__ import annotations


def ledger_authoritative_status(registry, capability_id: str) -> str | None:
    """Replay promotion records for a capability; return its final status.

    Returns None when the capability is unknown to both ledger and store.
    A capability never promoted replays to its admission status
    ("candidate").
    """
    final: str | None = None
    seen = False
    for record in registry.ledger.iter_records():
        if record.get("capability_id") != capability_id:
            continue
        seen = True
        final = record.get("to_status", final)
    if final is not None:
        return final
    manifest = registry.get(capability_id)
    if manifest is None:
        return None
    return manifest["authority"]["status"]


def projection_is_sound(registry, capability_id: str) -> bool:
    """True when the manifest projection agrees with the ledger replay."""
    manifest = registry.get(capability_id)
    if manifest is None:
        return False
    return manifest["authority"]["status"] == ledger_authoritative_status(
        registry, capability_id
    )
