"""Canonical JSON and digest primitives for VERGE content addressing.

Canonical JSON rules (normative for all VERGE content addressing):
- keys sorted at every depth
- separators ``','`` and ``':'`` with no whitespace
- UTF-8 text, non-ASCII preserved literally (``ensure_ascii=False``)
- NaN/Infinity rejected (``allow_nan=False``) — nondeterministic encodings
  are forbidden
- integers and floats keep their JSON type: ``1`` and ``1.0`` are distinct
  canonical bytes and therefore distinct digests
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_json(value: Any) -> str:
    """Serialize a JSON value to its canonical byte string."""
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def sha256_hex(data: str | bytes) -> str:
    """SHA-256 hex digest of a string (UTF-8) or byte payload."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def digest_json(value: Any) -> str:
    """Content digest of a JSON value: SHA-256 over its canonical form."""
    return sha256_hex(canonical_json(value))
