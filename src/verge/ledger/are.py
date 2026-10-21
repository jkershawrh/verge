"""ARE-anchored ledger adapter (R-07 production anchor).

Implements the same interface as :class:`verge.ledger.HashChainLedger`
(append / iter_records / verify / __len__) against the REAL
are-immutable-ledger gRPC service: Postgres-backed, per-entry-type SHA-256
hash chains, role-verified to lack UPDATE/DELETE at startup, with portable
proof receipts. This closes the local JSONL chain's tail-forgery limitation
(adversarial B2/B3): an OS-level attacker can no longer rewrite history
undetectably.

The ARE Python SDK is imported lazily from its repository location
(configurable via ``ARE_SDK_PATH``, defaulting to the sibling checkout) —
the base VERGE install stays grpc-free.

Record mapping: promotion records are stored verbatim as canonical JSON in
the entry content; ``entry_type`` namespaces the VERGE promotion chain.
ARE's own entry hash (V3 canonical, length-delimited fields) provides the
tamper evidence — a DIFFERENT, stronger scheme than the JSONL chain's.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Iterator

from verge.hashing import canonical_json

DEFAULT_ENTRY_TYPE = "verge.promotion"
DEFAULT_ENDPOINT = "localhost:19292"
DEFAULT_SDK_PATH = Path.home() / "Documents" / "are-immutable-ledger" / "sdks" / "python"


def _load_sdk(sdk_path: Path):
    sdk = Path(sdk_path)
    if str(sdk) not in sys.path:
        sys.path.insert(0, str(sdk))
    from ledger_client import LedgerClient  # noqa: PLC0415

    return LedgerClient


class AreLedger:
    """HashChainLedger-compatible adapter over are-immutable-ledger."""

    def __init__(
        self,
        *,
        endpoint: str = DEFAULT_ENDPOINT,
        entry_type: str = DEFAULT_ENTRY_TYPE,
        sdk_path: Path | str | None = None,
        agent_id: str = "verge-engine",
        api_token: str | None = None,
    ):
        sdk_path = Path(sdk_path or os.environ.get("ARE_SDK_PATH")
                        or DEFAULT_SDK_PATH)
        client_cls = _load_sdk(sdk_path)
        self._client = client_cls(endpoint, api_token=api_token)
        self._entry_type = entry_type
        self._agent_id = agent_id
        self._cache: list[dict] | None = None

    # -- HashChainLedger interface -------------------------------------

    def append(self, record: dict) -> dict:
        response = self._client.write(
            self._entry_type,
            self._agent_id,
            canonical_json(record),
            source_id="verge",
            idempotency_key=record.get("record_id") or None,
        )
        stored = dict(record)
        stored["are"] = {
            "entry_id": getattr(response, "entry_id", None),
            "chain_hash": getattr(response, "chain_hash", None)
            or getattr(response, "entry_hash", None),
        }
        self._cache = None  # invalidate
        return stored

    def iter_records(self) -> Iterator[dict]:
        return iter(self._records())

    def verify(self) -> tuple[bool, int | None]:
        result = self._client.verify_chain(self._entry_type)
        ok = bool(getattr(result, "valid", getattr(result, "ok", True)))
        if ok:
            return True, None
        bad = getattr(result, "first_invalid_index", None)
        return False, bad if bad is not None else 0

    def __len__(self) -> int:
        return len(self._records())

    # -- internals ------------------------------------------------------

    def _records(self) -> list[dict]:
        if self._cache is not None:
            return self._cache
        records = []
        for entry in self._client.query(entry_type=self._entry_type):
            content = entry.get("content") if isinstance(entry, dict) else getattr(entry, "content", b"")
            if isinstance(content, bytes):
                content = content.decode("utf-8")
            record = json.loads(content)
            if isinstance(entry, dict):
                record["are"] = {
                    "entry_id": entry.get("entry_id"),
                    "chain_hash": entry.get("chain_hash") or entry.get("entry_hash"),
                }
            records.append(record)
        records.sort(key=lambda r: (r.get("are") or {}).get("entry_id") or "")
        self._cache = records
        return records
