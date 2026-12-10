"""Content-addressed capability registry.

Design (normative):
- The ledger (``root/ledger/promotion.jsonl``) is the source of truth for
  authority transitions; the capability manifest file is a rebuildable
  projection (same pattern as shared-enterprise-memory). Every authority
  change appends a promotion record to the ledger and rewrites the
  manifest projection.
- Content addressing: ids are SHA-256 digests
  (``verge.hashing.digest_json``) of the object WITHOUT its own id field.
  The registry recomputes every binding and rejects mismatches — tamper
  detection, not trust.
- Invalid interfaces are rejected at the door: manifest, graph and every
  evidence record validate through the versioned contracts
  (``verge.contracts.validate``) before anything is stored.
- Verification and authorization are separate: an ``authorize`` transition
  requires passing property/differential evidence to exist in the
  registry, but the promotion record's policy/principal still decides.
  A capability with no passing verification evidence can NEVER be
  authorized.
- Phase 2 pilot: a ``qualify`` transition adopts the evaluation card
  (eval-cards ecosystem) as its qualification artifact. The manifest may
  carry an ``evaluation_card`` REFERENCE; present references are always
  structurally validated (content light-validated when locally
  available), and ``require_evaluation_cards`` (default False) makes a
  locally verifiable card REQUIRED. The promotion record's evidence
  carries the honest four-field card state, and claims the registry
  cannot reproduce are refused.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from verge.contracts import validate
from verge.evaluation_card import (
    resolve_card_content,
    validate_card_content,
    validate_card_reference,
)
from verge.hashing import digest_json
from verge.ledger.chain import HashChainLedger, compute_record_id

CAPABILITY_CONTRACT = "verge.capability"
GRAPH_CONTRACT = "verge.graph"
EVIDENCE_CONTRACT = "verge.verification-evidence"
PROMOTION_CONTRACT = "verge.promotion-record"

#: (from_status, event_type, to_status) tuples the registry will append.
LEGAL_TRANSITIONS = frozenset(
    {
        ("candidate", "qualify", "qualified"),
        ("qualified", "authorize", "authorized"),
        ("candidate", "revoke", "revoked"),
        ("qualified", "revoke", "revoked"),
        ("authorized", "revoke", "revoked"),
        ("qualified", "expire", "expired"),
        ("authorized", "expire", "expired"),
        ("revoked", "reactivate", "candidate"),
    }
)

#: Evidence kinds that can carry an authorization (empirical verification
#: kinds with actual execution coverage; 'static'/'type' alone cannot).
AUTHORIZING_EVIDENCE_KINDS = frozenset({"property", "differential"})


def _atomic_write_json(path: Path, payload: dict) -> None:
    """Write ``payload`` as JSON via tmp file + ``os.replace`` (crash-atomic)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = (
        json.dumps(
            payload,
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n"
    )
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent, prefix=path.name + ".", suffix=".tmp"
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _read_json_if_exists(path: Path) -> dict | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


class CapabilityRegistry:
    """Content-addressed store of capabilities, graphs, evidence and authority.

    Storage layout (normative):
    - ``root/capabilities/<capability_id>.json`` — manifest projection
    - ``root/graphs/<graph_digest>.json``
    - ``root/evidence/<evidence_id>.json``
    - ``root/evaluation-cards/<card_sha256>.json`` — locally deposited
      evaluation cards (read-only deposit point; the registry never
      writes cards, operators/pipelines deposit them)
    - ``root/ledger/promotion.jsonl`` — hash-chained promotion records
    """

    def __init__(
        self,
        root: Path,
        *,
        ledger=None,
        require_evaluation_cards: bool = False,
    ):
        self.root = Path(root)
        self.capabilities_dir = self.root / "capabilities"
        self.graphs_dir = self.root / "graphs"
        self.evidence_dir = self.root / "evidence"
        self.evaluation_cards_dir = self.root / "evaluation-cards"
        self.ledger_dir = self.root / "ledger"
        for directory in (
            self.capabilities_dir,
            self.graphs_dir,
            self.evidence_dir,
            self.evaluation_cards_dir,
            self.ledger_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
        # Phase 2 pilot flag (default False — backward compatible): when
        # true, the candidate→qualified transition REQUIRES a locally
        # verifiable evaluation_card reference on the manifest. When
        # false, a present card is still accepted and validated, never
        # required — the pilot adopts incrementally.
        self.require_evaluation_cards = bool(require_evaluation_cards)
        # R-07 anchor point: inject an AreLedger to back the promotion
        # chain with are-immutable-ledger (Postgres, role-verified
        # no-UPDATE/DELETE); default remains the local JSONL chain.
        self.ledger = ledger or HashChainLedger(
            self.ledger_dir / "promotion.jsonl"
        )

    # -- admission ---------------------------------------------------------

    def admit(self, manifest: dict, graph: dict, evidence: list[dict]) -> str:
        """Admit a candidate capability; returns its capability_id.

        Validates the manifest, graph and every evidence record against the
        versioned contracts (invalid interfaces are rejected at the door),
        enforces content-address bindings (graph_ref, capability_id,
        evidence_id), enforces the MVP safety invariant on permissions and
        requires authority.status == "candidate". Idempotent: admitting an
        already-registered capability_id returns the existing id — unless
        that capability was permanently revoked, in which case re-admission
        is refused (content blacklist, R-13).
        """
        validate(manifest, CAPABILITY_CONTRACT)
        validate(graph, GRAPH_CONTRACT)
        for evidence_record in evidence:
            validate(evidence_record, EVIDENCE_CONTRACT)

        graph_digest = digest_json(graph)
        if manifest["implementation"]["graph_ref"] != graph_digest:
            raise ValueError(
                "graph_ref mismatch: manifest declares "
                f"{manifest['implementation']['graph_ref']!r} but the graph "
                f"content as stored digests to {graph_digest!r}"
            )

        computed_capability_id = compute_record_id(manifest, "capability_id")
        if computed_capability_id != manifest["capability_id"]:
            raise ValueError(
                "capability_id binding mismatch: manifest body digests to "
                f"{computed_capability_id!r} but declares "
                f"{manifest['capability_id']!r}"
            )

        permissions = manifest["permissions"]
        if (
            permissions["side_effects"] != "none"
            or permissions["network"] is not False
            or permissions["filesystem"] is not False
        ):
            # Defense in depth: the current contract already encodes this
            # invariant; the registry enforces it independently so a future
            # contract relaxation cannot silently admit side-effectors.
            raise ValueError(
                "permissions rejected: MVP safety invariant allows only "
                "side_effects == 'none', network == False, filesystem == False"
            )

        card_reference = manifest.get("evaluation_card")
        if card_reference is not None:
            # Defense in depth (same pattern as permissions): the contract
            # encodes the reference shape; the registry independently
            # enforces structural validity so a contract relaxation cannot
            # silently admit garbage card references. The card is a
            # qualification REFERENCE — content is never vendored here.
            card_errors = validate_card_reference(card_reference)
            if card_errors:
                raise ValueError(
                    "evaluation_card reference rejected: "
                    + "; ".join(card_errors)
                )

        for evidence_record in evidence:
            computed_evidence_id = compute_record_id(evidence_record, "evidence_id")
            if computed_evidence_id != evidence_record["evidence_id"]:
                raise ValueError(
                    "evidence_id binding mismatch: evidence body digests to "
                    f"{computed_evidence_id!r} but declares "
                    f"{evidence_record['evidence_id']!r}"
                )

        if manifest["authority"]["status"] != "candidate":
            raise ValueError(
                "admission requires authority.status == 'candidate', got "
                f"{manifest['authority']['status']!r}"
            )

        capability_id = manifest["capability_id"]
        if (self.capabilities_dir / f"{capability_id}.json").is_file():
            if self.revocation_class(capability_id) == "permanent":
                # Content blacklist (R-13): the capability_id IS the content
                # digest, so identical content can only arrive here. The
                # idempotent path must refuse rather than silently return
                # the permanently-revoked id.
                raise ValueError(
                    "permanent revocation: capability "
                    f"{capability_id} is content-blacklisted; re-admission "
                    "refused"
                )
            return capability_id  # idempotent

        # Manifest written last: a crash mid-admit can leave orphan
        # graph/evidence files, never a manifest pointing at missing content.
        _atomic_write_json(self.graphs_dir / f"{graph_digest}.json", graph)
        for evidence_record in evidence:
            _atomic_write_json(
                self.evidence_dir / f"{evidence_record['evidence_id']}.json",
                evidence_record,
            )
        _atomic_write_json(
            self.capabilities_dir / f"{capability_id}.json", manifest
        )
        return capability_id

    # -- lookup ---------------------------------------------------------

    def get(self, capability_id: str) -> dict | None:
        """The stored manifest projection, or None when unknown.

        Integrity at read time (R-15 partial): the manifest's
        ``capability_id`` binding is re-verified on every read — the same
        discipline as ``get_graph`` re-verifying its content digest. A
        stored file whose declared id no longer matches the content
        address it was requested under (an id-field tamper, or one
        capability's file swapped under another's name) is never served;
        callers treat the None exactly like an unknown capability, i.e.
        fail-closed everywhere (``authorized()`` is false,
        ``update_authority`` refuses the promotion).

        Honest residual: the manifest projection carries MUTABLE authority
        state — ``authority.status`` and ``promotion_events`` are
        legitimate rewrite targets under D-010 (the ledger, not the file,
        is the source of truth), so the full body digest is deliberately
        NOT re-verified here; tampering of those mutable projection fields
        remains detected by ledger-authoritative replay, and deep content
        integrity of projections stays an open item under R-15
        (signatures/provenance).
        """
        manifest = _read_json_if_exists(
            self.capabilities_dir / f"{capability_id}.json"
        )
        if manifest is None:
            return None
        if not isinstance(manifest, dict):
            return None  # not a manifest shape — refuse, never serve
        if manifest.get("capability_id") != capability_id:
            return None  # id binding broken — refuse, never serve
        return manifest

    def get_graph(self, graph_digest: str) -> dict | None:
        """The graph stored under a digest, or None when unknown.

        Adversarial hardening: the content digest is re-verified on every
        read — a swapped or tampered ``graphs/<digest>.json`` is never
        served (returns None, which callers treat as graph-not-found)."""
        graph = _read_json_if_exists(self.graphs_dir / f"{graph_digest}.json")
        if graph is None:
            return None
        try:
            if digest_json(graph) != graph_digest:
                return None
        except (TypeError, ValueError):
            return None
        return graph

    def find_by_signature(
        self, task_type: str, input_schema: dict, output_schema: dict
    ) -> list[dict]:
        """Exact task-signature lookup: task_type equality plus schema digests.

        Returns matching manifests of every status and version; filtering
        by status is the caller's job. Semantic similarity is never proof
        of equivalence — only this exact digest match is.
        """
        input_digest = digest_json(input_schema)
        output_digest = digest_json(output_schema)
        matches = []
        for path in sorted(self.capabilities_dir.glob("*.json")):
            manifest = json.loads(path.read_text(encoding="utf-8"))
            signature = manifest["task_signature"]
            if (
                signature["task_type"] == task_type
                and signature["input_schema_digest"] == input_digest
                and signature["output_schema_digest"] == output_digest
            ):
                matches.append(manifest)
        return matches

    def authorized(self, capability_id: str) -> bool:
        """Ledger-authoritative executability check.

        The promotion ledger — not the manifest projection — decides whether
        a capability may execute (adversarial hardening: a tampered
        projection must never resurrect a revoked capability, even when a
        caller forgets to inject the engine-side authorization check).
        """
        status = None
        for record in self.ledger.iter_records():
            if record.get("capability_id") == capability_id:
                status = record.get("to_status", status)
        if status is None:
            manifest = self.get(capability_id)
            status = manifest["authority"]["status"] if manifest else None
        return status == "authorized"

    # -- evidence ---------------------------------------------------------

    def record_evidence(self, evidence: dict) -> str:
        """Validate, bind-check and store one verification-evidence record."""
        validate(evidence, EVIDENCE_CONTRACT)
        computed_evidence_id = compute_record_id(evidence, "evidence_id")
        if computed_evidence_id != evidence["evidence_id"]:
            raise ValueError(
                "evidence_id binding mismatch: evidence body digests to "
                f"{computed_evidence_id!r} but declares "
                f"{evidence['evidence_id']!r}"
            )
        _atomic_write_json(
            self.evidence_dir / f"{evidence['evidence_id']}.json", evidence
        )
        return evidence["evidence_id"]

    # -- authority ---------------------------------------------------------

    def update_authority(self, promotion_record: dict) -> dict:
        """Apply one lifecycle transition; returns the ledger-stored record.

        Validates the promotion contract and the record_id binding, checks
        the transition is legal against the current projected status,
        enforces the authorization evidence gate, refuses reactivation of
        permanently-revoked capabilities (content blacklist, R-13), appends
        the record to the hash-chained ledger (source of truth) and
        rewrites the manifest projection (authority.status +
        promotion_events). The record body — including an optional
        ``revocation_class`` on a revoke — is persisted verbatim in the
        ledger.
        """
        validate(promotion_record, PROMOTION_CONTRACT)
        computed_record_id = compute_record_id(promotion_record, "record_id")
        if computed_record_id != promotion_record["record_id"]:
            raise ValueError(
                "record_id binding mismatch: promotion record body digests "
                f"to {computed_record_id!r} but declares "
                f"{promotion_record['record_id']!r}"
            )

        capability_id = promotion_record["capability_id"]
        manifest = self.get(capability_id)
        if manifest is None:
            raise ValueError(f"unknown capability: {capability_id}")

        current_status = manifest["authority"]["status"]
        transition = (
            promotion_record["from_status"],
            promotion_record["event_type"],
            promotion_record["to_status"],
        )
        if (
            promotion_record["from_status"] != current_status
            or transition not in LEGAL_TRANSITIONS
        ):
            raise ValueError(
                f"illegal transition {transition!r}: capability "
                f"{capability_id} is {current_status!r}"
            )

        if promotion_record["event_type"] == "authorize":
            self._require_authorizing_evidence(promotion_record)

        if promotion_record["event_type"] == "qualify":
            self._require_evaluation_card(promotion_record, manifest)

        if promotion_record["event_type"] == "reactivate":
            if self.revocation_class(capability_id) == "permanent":
                # Permanent revocation is a content blacklist (R-13): the
                # transition is refused even when the record is otherwise
                # fully legal — fresh verification cannot launder content
                # that was permanently revoked.
                raise ValueError(
                    f"permanent revocation: capability {capability_id} is "
                    "permanently revoked and cannot reactivate"
                )
            # Adversarial hardening (B6): reactivation requires FRESH
            # evidence — every referenced evidence record must have been
            # created at/after the revocation, so stale evidence cannot
            # resurrect a revoked capability.
            last_revoke_at = self._last_revoke_at(capability_id)
            if last_revoke_at is not None:
                for evidence_id in promotion_record["evidence"]["evidence_ids"]:
                    record = _read_json_if_exists(
                        self.evidence_dir / f"{evidence_id}.json"
                    )
                    if record is None:
                        continue
                    if (record.get("created_at") or "") < last_revoke_at:
                        raise ValueError(
                            f"stale evidence {evidence_id}: created at "
                            f"{record.get('created_at')} before the "
                            f"revocation at {last_revoke_at}; reactivation "
                            "requires fresh verification evidence"
                        )

        stored = self.ledger.append(promotion_record)

        # Rewrite the projection; the ledger line remains the source of truth.
        manifest["authority"]["status"] = promotion_record["to_status"]
        manifest["authority"].setdefault("promotion_events", []).append(
            {
                "event_type": promotion_record["event_type"],
                "recorded_at": promotion_record["recorded_at"],
                "record_ref": promotion_record["record_id"],
            }
        )
        _atomic_write_json(
            self.capabilities_dir / f"{capability_id}.json", manifest
        )
        return stored

    def revocation_class(self, capability_id: str) -> str:
        """Replay the promotion ledger; the class of the LAST revoke.

        The ledger is the source of truth (D-010), so the verdict is
        independent of the manifest projection and survives registry
        restarts. Returns the last revoke record's ``revocation_class``
        ("advisory" when the record predates the field), or "" (empty
        string) when the capability was never revoked.
        """
        last_class = ""
        for record in self.ledger.iter_records():
            if record.get("capability_id") != capability_id:
                continue
            if record.get("event_type") == "revoke":
                last_class = record.get("revocation_class", "advisory")
        return last_class

    def _last_revoke_at(self, capability_id: str) -> str | None:
        """recorded_at of the LAST revoke for a capability (ledger replay),
        or None when never revoked."""
        last = None
        for record in self.ledger.iter_records():
            if (
                record.get("capability_id") == capability_id
                and record.get("event_type") == "revoke"
            ):
                last = record.get("recorded_at")
        return last

    def _require_authorizing_evidence(self, promotion_record: dict) -> None:
        """The authorization gate: passing verification evidence must exist.

        Verification and authorization are separate (AGENTS.md): the policy
        decides, but a capability with no passing property or differential
        evidence in the registry can NEVER be authorized.

        Adversarial hardening (experiments/adversarial/REPORT.md, B5): every
        referenced evidence record must also be BOUND to this capability's
        graph — evidence passing for a different graph must not authorize
        this capability (evidence-id reuse across capabilities is refused).

        Evidence integrity at decision time (R-15 partial, 2026-12-09
        audit): every referenced record's CONTENT DIGEST is re-verified
        before the record is treated as authorizing — the records were
        binding-checked when WRITTEN (``admit`` / ``record_evidence``),
        but the stored files can be edited afterwards, and a verdict
        flipped from 'fail' to 'pass' in place used to authorize. A
        mismatch is a typed failure: tamper detected, promotion refused.
        Honest residual: this closes TAMPERING of stored evidence, not
        FABRICATION — a freshly forged, digest-consistent record that an
        attacker can WRITE through ``admit``/``record_evidence`` still
        satisfies this gate; signatures/provenance remain open under R-15.
        """
        evidence_ids = promotion_record["evidence"]["evidence_ids"]
        missing = [
            evidence_id
            for evidence_id in evidence_ids
            if not (self.evidence_dir / f"{evidence_id}.json").is_file()
        ]
        if missing:
            raise ValueError(
                "authorize requires referenced evidence to exist in the "
                f"registry; missing: {missing}"
            )
        manifest = self.get(promotion_record["capability_id"])
        expected_graph = (
            manifest["implementation"]["graph_ref"] if manifest else None
        )
        saw_pass = False
        for evidence_id in evidence_ids:
            record = _read_json_if_exists(self.evidence_dir / f"{evidence_id}.json")
            if record is None:
                continue
            computed_evidence_id = None
            if isinstance(record, dict):
                try:
                    computed_evidence_id = compute_record_id(
                        record, "evidence_id"
                    )
                except (TypeError, ValueError):
                    # Non-canonical content (NaN, sets, ...) cannot both
                    # digest cleanly and have been stored honestly.
                    computed_evidence_id = None
            if computed_evidence_id != evidence_id:
                raise ValueError(
                    f"authorization evidence {evidence_id} is tampered: the "
                    "stored content no longer digests to the id it is "
                    f"referenced by (digests to {computed_evidence_id!r}); "
                    "evidence integrity is re-verified at the decision and "
                    "tampered records are never authority"
                )
            if (
                expected_graph is not None
                and record.get("graph_ref") != expected_graph
            ):
                raise ValueError(
                    f"authorization evidence {evidence_id} is bound to graph "
                    f"{record.get('graph_ref')} but this capability "
                    f"implements {expected_graph}; evidence-id reuse across "
                    "capabilities is refused"
                )
            if (
                record.get("verdict") == "pass"
                and record.get("kind") in AUTHORIZING_EVIDENCE_KINDS
            ):
                saw_pass = True
        if not saw_pass:
            raise ValueError(
                "authorize requires at least one evidence record with verdict "
                "'pass' and kind 'property' or 'differential'; verification is "
                "separate from authorization and cannot be skipped"
            )

    # -- evaluation cards (Phase 2 pilot) ---------------------------------

    def evaluation_card_state(self, capability_id: str) -> dict | None:
        """The honest evaluation-card state for a capability; None when unknown.

        Four separate transparency fields (never conflated):
        - ``card_required`` — the registry's promotion policy demanded a card
        - ``card_present`` — the manifest carries an ``evaluation_card``
        - ``card_structurally_valid`` — the reference passed structural
          validation (false when no card is present)
        - ``card_verified`` — the card CONTENT was locally available and
          passed light validation (false when unavailable — never guessed)

        Never raises: honest states, including failure states, are data;
        refusal decisions are made by the qualify gate. Used by the engine
        to embed promotion evidence and by ``explain_capability`` to
        surface verification state.
        """
        manifest = self.get(capability_id)
        if manifest is None:
            return None
        return self._evaluation_card_analysis(manifest)["state"]

    def _evaluation_card_analysis(self, manifest: dict) -> dict:
        """Full card analysis for a manifest (state + errors + availability)."""
        reference = manifest.get("evaluation_card")
        state = {
            "card_required": self.require_evaluation_cards,
            "card_present": reference is not None,
            "card_structurally_valid": False,
            "card_verified": False,
        }
        if reference is None:
            return {
                "state": state,
                "structural_errors": [],
                "content_available": False,
                "content_errors": [],
            }
        structural_errors = validate_card_reference(reference)
        if structural_errors:
            return {
                "state": state,
                "structural_errors": structural_errors,
                "content_available": False,
                "content_errors": [],
            }
        content = resolve_card_content(
            reference, card_store=self.evaluation_cards_dir
        )
        content_errors: list[str] = []
        if content is not None:
            content_errors = validate_card_content(
                content, expected_digest=reference.get("card_digest")
            )
        state["card_structurally_valid"] = True
        state["card_verified"] = content is not None and not content_errors
        return {
            "state": state,
            "structural_errors": [],
            "content_available": content is not None,
            "content_errors": content_errors,
        }

    def _require_evaluation_card(
        self, promotion_record: dict, manifest: dict
    ) -> None:
        """The qualification gate (Phase 2 pilot): an evaluation card.

        Ecosystem convergence (ECOSYSTEM_ROADMAP Phase 2): the evaluation
        card becomes the single qualification artifact. The pilot flag
        ``require_evaluation_cards`` decides whether the candidate→
        qualified transition REQUIRES a locally verifiable card
        reference; in default (pilot-off) mode a present card is accepted
        and validated, never required — the pilot adopts incrementally.

        Honest rules, independent of the flag:
        - a PRESENT reference must be structurally valid (accepted and
          validated, never rubber-stamped);
        - when card content is locally available it must pass light
          validation (essentials + card_sha256 binding) — an available
          but invalid card refuses the transition;
        - unavailable content does NOT refuse in default mode: it is
          recorded as ``card_verified: false`` in the promotion evidence;
        - the record's embedded ``evidence.evaluation_card`` must agree
          with the registry's own computation — the ledger never records
          card claims the registry cannot reproduce;
        - in required mode the record must carry that honest evidence at
          all, and the card must be locally verifiable (a structurally
          valid reference to unavailable content would make the gate
          decorative).
        """
        analysis = self._evaluation_card_analysis(manifest)
        state = analysis["state"]

        if analysis["structural_errors"]:
            raise ValueError(
                "qualify refused: evaluation_card reference is structurally "
                "invalid: " + "; ".join(analysis["structural_errors"])
            )
        if analysis["content_available"] and analysis["content_errors"]:
            raise ValueError(
                "qualify refused: evaluation card content failed "
                "validation: " + "; ".join(analysis["content_errors"])
            )

        if state["card_required"]:
            if not state["card_present"]:
                raise ValueError(
                    "qualify refused: require_evaluation_cards=true and the "
                    "capability manifest carries no evaluation_card reference"
                )
            if not state["card_verified"]:
                raise ValueError(
                    "qualify refused: require_evaluation_cards=true demands "
                    "a locally verifiable evaluation card; the reference is "
                    "structurally valid but its content is not available "
                    "for validation (card_verified=false)"
                )

        claimed = (promotion_record.get("evidence") or {}).get(
            "evaluation_card"
        )
        if claimed is None:
            if state["card_required"]:
                raise ValueError(
                    "qualify refused: require_evaluation_cards=true demands "
                    "honest evaluation_card evidence in the promotion record"
                )
            return
        if claimed != state:
            raise ValueError(
                "qualify refused: promotion record evaluation_card evidence "
                f"{claimed!r} disagrees with the registry state {state!r}"
            )
