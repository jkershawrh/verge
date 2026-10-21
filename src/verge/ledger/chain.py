"""Append-only hash-chained ledger — local stand-in for the
are-immutable-ledger pattern (append-only, chained hashes, verifiable).

Normative properties:
- append-only: existing bytes are never rewritten or deleted; every append
  preserves the previous file content byte-for-byte as a prefix
- hash-chained: each stored record carries ``{"chain": {"index",
  "prev_hash", "hash"}}`` where ``hash`` is
  ``digest_json(record with chain minus "hash")`` and ``prev_hash`` is the
  previous record's hash (``"0" * 64`` for the genesis record)
- crash-atomic: every append writes the full new content to a temporary
  file in the same directory and atomically replaces the ledger file via
  ``os.replace``; the on-disk ledger is therefore always either the old
  content or the new content, never a partial line
- verifiable: :meth:`HashChainLedger.verify` replays index sequence,
  prev_hash linkage and digest correctness and reports the first bad index

Honest limitations (by design of a local stand-in): an unanchored hash
chain cannot detect tail forgery (editing the last record's body and
recomputing its hash) or truncation of trailing records. The production
answer is anchoring to an external immutable ledger; this file provides
the same append/chained-hash/verify discipline locally.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

from verge.hashing import canonical_json, digest_json

GENESIS_HASH = "0" * 64


def compute_record_id(record: dict, id_field: str) -> str:
    """Content digest of a record minus its own id field.

    The binding convention for evidence_id / record_id / capability_id:
    the id is the SHA-256 digest of the canonical record body without the
    id field itself. Consumers recompute this digest and reject mismatches
    (tamper detection).
    """
    body = {key: value for key, value in record.items() if key != id_field}
    return digest_json(body)


class HashChainLedger:
    """Append-only JSON-lines ledger with per-record hash chaining."""

    def __init__(self, path: Path):
        self.path = Path(path)

    # -- reading ---------------------------------------------------------

    def iter_records(self) -> Iterator[dict]:
        """Yield every stored record in append order."""
        if not self.path.is_file():
            return
        with self.path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    yield json.loads(line)

    def __len__(self) -> int:
        return sum(1 for _ in self.iter_records())

    # -- appending ---------------------------------------------------------

    def append(self, record: dict) -> dict:
        """Append one record and return the stored record (with chain block).

        Assigns ``{"chain": {"index": i, "prev_hash": <hex or genesis>,
        "hash": <digest>}}`` where the hash covers the record body plus the
        chain block without the hash itself. The caller-supplied record is
        never mutated; any caller-supplied ``chain`` block is replaced.
        """
        records = list(self.iter_records())
        index = len(records)
        prev_hash = records[-1]["chain"]["hash"] if records else GENESIS_HASH

        body = {key: value for key, value in record.items() if key != "chain"}
        chained = dict(body)
        chained["chain"] = {"index": index, "prev_hash": prev_hash}
        record_hash = digest_json(chained)

        stored = dict(body)
        stored["chain"] = {
            "index": index,
            "prev_hash": prev_hash,
            "hash": record_hash,
        }

        # Preserve the existing bytes exactly (append-only); write the full
        # new content via tmp + os.replace so a crash never leaves a
        # partial line.
        existing = self.path.read_bytes() if self.path.is_file() else b""
        line = (canonical_json(stored) + "\n").encode("utf-8")
        self._replace_atomically(existing + line)
        return stored

    def _replace_atomically(self, content: bytes) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp"
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.path)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
        self._fsync_directory()

    def _fsync_directory(self) -> None:
        """Best-effort directory fsync so the rename itself is durable."""
        try:
            dir_fd = os.open(self.path.parent, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(dir_fd)
        except OSError:
            pass
        finally:
            os.close(dir_fd)

    # -- verification ---------------------------------------------------------

    def verify(self) -> tuple[bool, int | None]:
        """Replay the chain; return ``(ok, first_bad_index)``.

        Checks, per record and in order: index sequence, prev_hash linkage
        and hash correctness (recomputed over the record with chain minus
        hash). Any tampered byte makes the JSON parse or the recomputed
        digest fail at that record's index. An absent ledger is vacuously
        valid.
        """
        if not self.path.is_file():
            return (True, None)
        prev_hash = GENESIS_HASH
        index = 0
        with self.path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    return (False, index)
                if not isinstance(record, dict):
                    return (False, index)
                chain = record.get("chain")
                if not isinstance(chain, dict):
                    return (False, index)
                if chain.get("index") != index:
                    return (False, index)
                if chain.get("prev_hash") != prev_hash:
                    return (False, index)
                replay = {
                    key: value for key, value in record.items() if key != "chain"
                }
                replay["chain"] = {
                    "index": chain["index"],
                    "prev_hash": chain["prev_hash"],
                }
                if digest_json(replay) != chain.get("hash"):
                    return (False, index)
                prev_hash = chain["hash"]
                index += 1
        return (True, None)
