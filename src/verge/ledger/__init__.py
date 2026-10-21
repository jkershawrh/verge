"""Append-only hash-chained ledger — local stand-in for are-immutable-ledger.

Exports the ledger chain and the content-addressing id helper used for
evidence_id / record_id / capability_id bindings across the registry.
"""

from verge.ledger.chain import GENESIS_HASH, HashChainLedger, compute_record_id

__all__ = ["GENESIS_HASH", "HashChainLedger", "compute_record_id"]
