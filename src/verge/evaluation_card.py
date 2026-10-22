"""Evaluation-card reference validation — Phase 2 pilot adoption.

The ecosystem is converging on the evaluation card (the eval-cards repo;
governed-ai-platform ECOSYSTEM_ROADMAP Phase 2) as the single
qualification artifact. VERGE's promotion lifecycle adopts it as a
qualification REFERENCE on the capability manifest: the card itself
lives in the eval-cards ecosystem and is never vendored into capability
content (the graph is the implementation; the manifest is the
content-addressed identity).

Honest scope (deliberately light — this is a pilot adoption, not a
re-implementation of eval-cards):

- Structural validation of the REFERENCE: digest format, uri shape,
  schema_version string. No full JSON-Schema machinery is vendored.
- When card CONTENT is locally available — a ``file://`` uri, or a
  deposit in the registry's evaluation-cards store addressed by
  ``card_digest`` — a light validation of the evaluation-card-v1
  essentials: ``schema_version``, ``verdict``, ``construct`` presence,
  plus the card's self-declared ``card_sha256`` binding (the eval-cards
  canonicalization is identical to ``verge.hashing``: sorted-key
  compact JSON, UTF-8, SHA-256 — so the binding check reuses existing
  machinery).
- Content that is NOT locally available is reported as unverified —
  never guessed, and never fetched: the engine makes no network calls
  (safety boundary), and the eval-cards MCP consumer integration is
  Phase 3, not the engine.

A receipt proves a card was recorded — never that its claim is true,
and never authorizes anything. Nothing here changes that: a verified
card reference is qualification EVIDENCE, not execution authority.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import unquote, urlparse

from verge.hashing import digest_json

#: The card schema version this module light-validates against
#: (``schemas/evaluation-card-v1.schema.json`` in the eval-cards repo
#: pins it as a const).
CARD_SCHEMA_VERSION = "fabric.evaluation-card/v1"

_HEX64 = re.compile(r"[0-9a-f]{64}")
_URI = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*:\S+")
_ISO_DATETIME = re.compile(r"\d{4}-\d{2}-\d{2}T\S+")

_REFERENCE_FIELDS = frozenset(
    {"card_uri", "card_digest", "issued_at", "schema_version"}
)


def validate_card_reference(reference: object) -> list[str]:
    """Structurally validate an ``evaluation_card`` manifest reference.

    The reference is a LOCATOR, not a card: it must carry exactly one of
    ``card_uri`` (a URI with a scheme — ``https://…``, ``file://…``) or
    ``card_digest`` (a 64-hex sha-256, the card's ``card_sha256``), plus
    ``issued_at`` (ISO-8601 date-time string) and ``schema_version``
    (non-empty string). Returns the list of violations; empty when valid.
    """
    if not isinstance(reference, dict):
        return ["evaluation_card reference must be a JSON object"]

    errors: list[str] = []
    uri = reference.get("card_uri")
    card_digest = reference.get("card_digest")

    if uri is None and card_digest is None:
        errors.append(
            "reference must carry card_uri or card_digest (the card locator)"
        )
    if card_digest is not None and (
        not isinstance(card_digest, str) or not _HEX64.fullmatch(card_digest)
    ):
        errors.append(
            "card_digest must be a 64-character lowercase hex sha-256 digest"
        )
    if uri is not None and (
        not isinstance(uri, str) or not _URI.fullmatch(uri)
    ):
        errors.append(
            "card_uri must be a URI with a scheme (e.g. https://… or file://…)"
        )

    issued_at = reference.get("issued_at")
    if not isinstance(issued_at, str) or not _ISO_DATETIME.fullmatch(issued_at):
        errors.append("issued_at must be an ISO-8601 date-time string")

    schema_version = reference.get("schema_version")
    if not isinstance(schema_version, str) or not schema_version.strip():
        errors.append("schema_version must be a non-empty string")

    extra = sorted(set(reference) - _REFERENCE_FIELDS)
    if extra:
        errors.append(
            "unknown reference fields (the reference is a locator, not a "
            f"card): {extra}"
        )
    return errors


def validate_card_content(
    card: object, *, expected_digest: str | None = None
) -> list[str]:
    """Lightly validate evaluation-card CONTENT against the v1 essentials.

    Checks (deliberately not the full JSON schema): ``schema_version``
    is the v1 const, ``verdict`` and ``construct`` are present objects,
    and the self-declared ``card_sha256`` actually binds to the content
    (eval-cards treats a digest mismatch as an edited — adversarial —
    card, and so does this check). When ``expected_digest`` is given
    (the digest the manifest referenced), the content must match it.

    Returns the list of violations; empty when valid.
    """
    if not isinstance(card, dict):
        return ["card content must be a JSON object"]

    errors: list[str] = []

    if card.get("schema_version") != CARD_SCHEMA_VERSION:
        errors.append(
            "schema_version must be "
            f"{CARD_SCHEMA_VERSION!r}, got {card.get('schema_version')!r}"
        )
    verdict = card.get("verdict")
    if not isinstance(verdict, dict) or not verdict:
        errors.append("verdict must be a non-empty object")
    construct = card.get("construct")
    if not isinstance(construct, dict) or not construct:
        errors.append("construct must be a non-empty object")

    declared = card.get("card_sha256")
    if not isinstance(declared, str) or not _HEX64.fullmatch(declared):
        errors.append(
            "card_sha256 must be a 64-character lowercase hex digest"
        )
        return errors

    body = {key: value for key, value in card.items() if key != "card_sha256"}
    try:
        computed = digest_json(body)
    except (TypeError, ValueError):
        errors.append("card content is not canonical-JSON representable")
        return errors
    if computed != declared:
        errors.append(
            "card_sha256 mismatch: content digests to "
            f"{computed} but declares {declared} — the card has been edited"
        )
    if expected_digest is not None and computed != expected_digest:
        errors.append(
            "card content does not match the referenced digest "
            f"{expected_digest}"
        )
    return errors


def resolve_card_content(
    reference: dict, *, card_store: Path | None = None
) -> dict | None:
    """Locate evaluation-card content LOCALLY; None when unavailable.

    Resolution order: a ``file://`` uri (the only uri scheme readable
    without network access — https and friends are never fetched, per
    the engine's no-network safety boundary), then the registry's
    evaluation-cards store (``<card_store>/<card_digest>.json`` — the
    natural deposit point for digest-referenced cards). Read or parse
    failures fall through to the next source; ultimately the card is
    honestly reported as unavailable (never guessed).
    """
    sources: list[Path] = []

    uri = reference.get("card_uri")
    if isinstance(uri, str) and uri.startswith("file:"):
        parsed = urlparse(uri)
        if parsed.path:
            sources.append(Path(unquote(parsed.path)))

    card_digest = reference.get("card_digest")
    if (
        card_store is not None
        and isinstance(card_digest, str)
        and _HEX64.fullmatch(card_digest)
    ):
        sources.append(Path(card_store) / f"{card_digest}.json")

    for path in sources:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if isinstance(data, dict):
            return data
    return None
