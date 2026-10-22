"""TDD — Phase 2 convergence: the evaluation card as qualification artifact.

Red-first discipline: every test here was written and observed failing
before the evaluation-card adoption existed (contract, registry gate,
engine evidence, wiring flag, gateway explanation).

Design under test (governed-ai-platform ECOSYSTEM_ROADMAP Phase 2,
pilot-mode-gated; card format governed by the eval-cards repo):

- A capability manifest MAY carry an ``evaluation_card`` REFERENCE
  (``{card_uri or card_digest, issued_at, schema_version}``). The
  registry stores it as-is: content-addressed manifests stay
  authoritative for capability identity — the card is qualification
  metadata, never capability content (the graph is the implementation).
- ``require_evaluation_cards`` (registry flag, default False — pilot
  mode) makes the candidate→qualified transition REQUIRE a valid card
  reference. Default: a present card is accepted and validated, never
  required — the pilot adopts incrementally.
- Present references are structurally validated (digest format, uri
  shape, schema_version string). When card CONTENT is locally available
  (a file:// uri or a deposit in the registry's evaluation-cards store)
  it is light-validated against the evaluation-card-v1 essentials
  (schema_version, verdict, construct) plus the card's self-declared
  card_sha256 binding. Unavailable content is honestly recorded as
  ``card_verified: false`` — never fetched, never guessed (the
  eval-cards MCP consumer integration is Phase 3, not the engine).
- Promotion evidence records the honest state as four separate fields:
  ``card_required``, ``card_present``, ``card_structurally_valid``,
  ``card_verified`` — and the registry refuses records whose embedded
  claims it cannot reproduce.
- ``explain_capability`` surfaces the reference and its verification
  state when present.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

EXAMPLES = Path(__file__).resolve().parents[2] / "contracts" / "examples"
NOW = "2026-10-21T00:00:00Z"
CARD_SCHEMA_VERSION = "fabric.evaluation-card/v1"


# -- fixture builders (golden examples + real digests) -----------------------


def load_example(name: str) -> dict:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def digest(value) -> str:
    from verge.hashing import digest_json

    return digest_json(value)


def compute_id(record: dict, id_field: str) -> str:
    from verge.ledger.chain import compute_record_id

    return compute_record_id(record, id_field)


def make_graph() -> dict:
    return load_example("graph.valid.json")


def make_evidence(graph_digest: str) -> dict:
    evidence = load_example("verification-evidence.valid.json")
    evidence["capability_id"] = None
    evidence["graph_ref"] = graph_digest
    evidence["kind"] = "property"
    evidence["verdict"] = "pass"
    evidence["evidence_id"] = compute_id(evidence, "evidence_id")
    return evidence


def make_manifest(
    graph_digest: str,
    evidence_ids=(),
    *,
    evaluation_card: dict | None = None,
    task_type: str = "data.string.normalize_email_list",
) -> dict:
    manifest = load_example("capability-manifest.valid.json")
    manifest["task_signature"]["task_type"] = task_type
    manifest["task_signature"]["input_schema_digest"] = digest(manifest["input_schema"])
    manifest["task_signature"]["output_schema_digest"] = digest(
        manifest["output_schema"]
    )
    manifest["implementation"]["graph_ref"] = graph_digest
    manifest["implementation"]["implementation_digest"] = graph_digest
    manifest["verification"] = [
        {
            "evidence_id": evidence_id,
            "kind": "property",
            "verdict": "pass",
            "recorded_at": NOW,
        }
        for evidence_id in evidence_ids
    ]
    manifest["authority"] = {"status": "candidate", "promotion_events": []}
    if evaluation_card is not None:
        manifest["evaluation_card"] = evaluation_card
    manifest["capability_id"] = compute_id(manifest, "capability_id")
    return manifest


def make_promotion(
    capability_id: str,
    event_type: str,
    from_status: str,
    to_status: str,
    evidence_ids=(),
    *,
    evaluation_card: dict | None = None,
) -> dict:
    record = load_example("promotion-record.valid.json")
    record["capability_id"] = capability_id
    record["event_type"] = event_type
    record["from_status"] = from_status
    record["to_status"] = to_status
    record["evidence"] = {
        "evidence_ids": list(evidence_ids),
        "policy_id": "policy:default@1",
        "satisfied_gates": ["property>=50-cases"],
    }
    if evaluation_card is not None:
        record["evidence"]["evaluation_card"] = evaluation_card
    record["reason"] = f"{event_type}: {from_status} -> {to_status}"
    record["record_id"] = compute_id(record, "record_id")
    return record


def make_registry(tmp_path, *, require_evaluation_cards: bool = False):
    from verge.registry.store import CapabilityRegistry

    return CapabilityRegistry(
        tmp_path, require_evaluation_cards=require_evaluation_cards
    )


def admit_with_card(tmp_path, reference: dict, *, require: bool = False):
    """Registry + capability_id for an admitted manifest carrying ``reference``."""
    registry = make_registry(tmp_path, require_evaluation_cards=require)
    graph = make_graph()
    graph_dig = digest(graph)
    evidence = make_evidence(graph_dig)
    manifest = make_manifest(
        graph_dig, [evidence["evidence_id"]], evaluation_card=reference
    )
    capability_id = registry.admit(manifest, graph, [evidence])
    return registry, capability_id, evidence


def admit_without_card(tmp_path, *, require: bool = False):
    registry = make_registry(tmp_path, require_evaluation_cards=require)
    graph = make_graph()
    graph_dig = digest(graph)
    evidence = make_evidence(graph_dig)
    manifest = make_manifest(graph_dig, [evidence["evidence_id"]])
    capability_id = registry.admit(manifest, graph, [evidence])
    return registry, capability_id, evidence


# -- a realistic evaluation card (fixture-shaped, real digest) ----------------


def make_card(
    *,
    schema_version: str = CARD_SCHEMA_VERSION,
    with_construct: bool = True,
    honest_digest: bool = True,
) -> dict:
    """A full evaluation-card-v1 shaped card with a REAL card_sha256.

    Modeled on the eval-cards golden fixture: same field structure, same
    honesty level (REHEARSAL label, non-claimable reliability,
    authorizes_execution=false). The digest is recomputed via
    verge.hashing so no hardcoded hex can drift — the card is provably
    self-consistent.
    """
    card = {
        "schema_version": schema_version,
        "issued_at": "2026-10-21T00:00:00+00:00",
        "mode": "portable-pilot",
        "construct": {
            "statement": (
                "Whether the capability normalizes every email in a "
                "list to trimmed lowercase form."
            ),
            "metric": (
                "Exact-output match against the frozen family reference "
                "per case within the declared per-trial deadline."
            ),
            "gaming_analysis": (
                "A digest-keyed replay table could satisfy exact-output "
                "grading without transformation capability, so evidence "
                "labels separate LIVE from REHEARSAL."
            ),
            "construct_sha256": "0" * 64,
        },
        "evaluation": {
            "source_schema_version": "verge.task/v1",
            "source_id": "pilot-qualification-v1",
            "binding_sha256": "1" * 64,
            "measured_sha256": "2" * 64,
            "split": "development",
        },
        "systems": [
            {
                "system_id": "verge-compiled-capability",
                "scaffold": {
                    "adapter": "verge",
                    "procedure_revision": "pilot-procedure-v1",
                },
                "model_binding": {
                    "candidate_kind": "compiled-graph",
                    "profile_sha256": "3" * 64,
                },
                "evidence_label": "OFFLINE",
                "repetition": {
                    "trials_per_case": 2,
                    "case_count": 2,
                    "total_trials": 4,
                    "incomplete_trials": 0,
                },
                "single_attempt_rate": {
                    "value": 1.0,
                    "passed": 4,
                    "total": 4,
                    "wilson_95": [0.5100, 1.0],
                },
                "pass_at_k": {
                    "value": 1.0,
                    "passed": 2,
                    "total": 2,
                    "wilson_95": [0.3424, 1.0],
                },
                "pass_all_k": {
                    "value": 1.0,
                    "passed": 2,
                    "total": 2,
                    "k": 2,
                    "wilson_95": [0.3424, 1.0],
                },
                "reliability_claimable": False,
                "reliability_note": (
                    "Pilot cohort; consistency is not claimable for this "
                    "cell."
                ),
                "performance": {
                    "latency": {"unit": "milliseconds", "mean": 0.1, "max": 0.2},
                    "model_calls": 0,
                    "deadline": {"unit": "seconds", "value": 60},
                },
                "scope": "pilot cohort, deterministic graph execution",
            }
        ],
        "uncertainty": {
            "method": "Wilson score interval (z=1.96) on binomial case outcomes",
            "judge_error_included": False,
            "grading_basis": ["deterministic reference comparison"],
            "notes": "Reference-authoring error remains unquantified.",
        },
        "holdout_policy": {
            "split": "development",
            "case_origins": ["synthetic"],
            "statement": (
                "Declared held-out status does not independently "
                "establish non-contamination."
            ),
        },
        "verdict": {
            "color": "GREEN",
            "quality": "passed",
            "authorizes_execution": False,
        },
        "limits": (
            "Bounded pilot execution; no operational claim follows from "
            "this card."
        ),
    }
    if not with_construct:
        del card["construct"]
    body = {k: v for k, v in card.items() if k != "card_sha256"}
    card["card_sha256"] = digest(body)
    if not honest_digest:
        # simulate an edited card: the declared digest no longer matches
        card["card_sha256"] = "f" * 64
    return card


def write_card(directory: Path, card: dict) -> Path:
    path = Path(directory) / "evaluation-card.json"
    path.write_text(json.dumps(card, indent=2), encoding="utf-8")
    return path


def uri_reference(card_file: Path) -> dict:
    return {
        "card_uri": card_file.as_uri(),
        "issued_at": NOW,
        "schema_version": CARD_SCHEMA_VERSION,
    }


def digest_reference(card: dict) -> dict:
    return {
        "card_digest": card["card_sha256"],
        "issued_at": NOW,
        "schema_version": CARD_SCHEMA_VERSION,
    }


def deposit_card(registry, card: dict) -> None:
    """Deposit a card into the registry's evaluation-cards store."""
    store = Path(registry.root) / "evaluation-cards"
    store.mkdir(parents=True, exist_ok=True)
    (store / f"{card['card_sha256']}.json").write_text(
        json.dumps(card), encoding="utf-8"
    )


TASK = {
    "task_type": "data.string.normalize_email_list",
    "input": {"emails": ["  Alice@Example.COM "]},
    "input_schema": {
        "type": "object", "required": ["emails"],
        "properties": {"emails": {"type": "array", "items": {"type": "string"}}},
    },
    "output_schema": {
        "type": "object", "required": ["normalized"],
        "properties": {"normalized": {"type": "array", "items": {"type": "string"}}},
    },
    "example_input": {"emails": [" Bob@Example.COM "]},
    "example_expected": {"normalized": ["bob@example.com"]},
}


def make_task() -> dict:
    task = dict(TASK)
    task.pop("example_input", None)
    task.pop("example_expected", None)
    task["task_id"] = "aaaa1111-2222-3333-4444-555555555555"
    task["contract_version"] = "1.0.0"
    task["acceptance"] = {
        "properties": [
            {"description": "matches family reference", "kind": "differential",
             "expression": None}
        ],
        "test_cases": [
            {"name": "example", "input": TASK["example_input"],
             "expected": TASK["example_expected"]}
        ],
    }
    task["provenance"] = {"origin": "test", "created_at": NOW}
    return task


# -- the light validators: structural reference validation -------------------


def test_validate_card_reference_accepts_uri_and_digest_forms():
    from verge.evaluation_card import validate_card_reference

    assert validate_card_reference(uri_reference(Path("/tmp/card.json"))) == []
    assert validate_card_reference(digest_reference(make_card())) == []
    # both forms together are allowed (uri plus its digest)
    both = {**uri_reference(Path("/tmp/card.json")),
            "card_digest": "a" * 64}
    assert validate_card_reference(both) == []


def test_validate_card_reference_rejects_malformed_references():
    from verge.evaluation_card import validate_card_reference

    # no locator at all
    assert validate_card_reference(
        {"issued_at": NOW, "schema_version": CARD_SCHEMA_VERSION}
    )
    # bad digest format
    assert validate_card_reference(
        {"card_digest": "not-hex", "issued_at": NOW,
         "schema_version": CARD_SCHEMA_VERSION}
    )
    # uri without a scheme is not a uri
    assert validate_card_reference(
        {"card_uri": "/tmp/card.json", "issued_at": NOW,
         "schema_version": CARD_SCHEMA_VERSION}
    )
    # missing / malformed metadata
    assert validate_card_reference({"card_digest": "a" * 64})
    assert validate_card_reference(
        {"card_digest": "a" * 64, "issued_at": "yesterday",
         "schema_version": CARD_SCHEMA_VERSION}
    )
    assert validate_card_reference(
        {"card_digest": "a" * 64, "issued_at": NOW, "schema_version": ""}
    )
    # unknown fields are refused (the reference is a locator, not a card)
    assert validate_card_reference(
        {"card_digest": "a" * 64, "issued_at": NOW,
         "schema_version": CARD_SCHEMA_VERSION, "verdict": "GREEN"}
    )


# -- the light validators: inline content validation --------------------------


def test_validate_card_content_accepts_valid_card_inline():
    from verge.evaluation_card import validate_card_content

    card = make_card()
    assert validate_card_content(card) == []
    # the reference digest binds to the exact card bytes
    assert validate_card_content(
        card, expected_digest=card["card_sha256"]
    ) == []


def test_validate_card_content_rejects_card_missing_essentials():
    from verge.evaluation_card import validate_card_content

    card = make_card(with_construct=False)
    errors = validate_card_content(card)
    assert any("construct" in e for e in errors)

    wrong_version = make_card(schema_version="fabric.evaluation-card/v2")
    errors = validate_card_content(wrong_version)
    assert any("schema_version" in e for e in errors)

    no_verdict = make_card()
    del no_verdict["verdict"]
    no_verdict["card_sha256"] = digest(
        {k: v for k, v in no_verdict.items() if k != "card_sha256"}
    )
    errors = validate_card_content(no_verdict)
    assert any("verdict" in e for e in errors)


def test_validate_card_content_rejects_edited_card():
    """A card whose declared digest does not match its content has been
    edited — eval-cards treats that as adversarial, and so do we."""
    from verge.evaluation_card import validate_card_content

    edited = make_card(honest_digest=False)
    errors = validate_card_content(edited)
    assert any("card_sha256" in e for e in errors)

    # content that does not match the referenced digest is a binding failure
    card = make_card()
    errors = validate_card_content(card, expected_digest="b" * 64)
    assert any("referenced digest" in e for e in errors)


# -- manifest round-trip (design 1) -------------------------------------------


def test_manifest_round_trips_evaluation_card_reference(tmp_path):
    card = make_card()
    card_file = write_card(tmp_path, card)
    reference = uri_reference(card_file)

    registry = make_registry(tmp_path)
    graph = make_graph()
    graph_dig = digest(graph)
    evidence = make_evidence(graph_dig)
    manifest = make_manifest(
        graph_dig, [evidence["evidence_id"]], evaluation_card=reference
    )

    capability_id = registry.admit(manifest, graph, [evidence])

    # stored as-is: the reference survives the round-trip verbatim
    assert registry.get(capability_id)["evaluation_card"] == reference
    # and the stored manifest is exactly what was admitted
    assert registry.get(capability_id) == manifest


def test_card_reference_participates_in_capability_identity(tmp_path):
    """Content-addressed manifests stay authoritative for capability
    identity: the card reference is part of the manifest body, so a
    different card reference is a different capability."""
    card_file = write_card(tmp_path, make_card())
    graph = make_graph()
    graph_dig = digest(graph)
    evidence = make_evidence(graph_dig)

    manifest_a = make_manifest(
        graph_dig, [evidence["evidence_id"]],
        evaluation_card=uri_reference(card_file),
    )
    other_reference = uri_reference(card_file)
    other_reference["schema_version"] = "fabric.evaluation-card/v1.1"
    manifest_b = make_manifest(
        graph_dig, [evidence["evidence_id"]], evaluation_card=other_reference
    )

    assert manifest_a["capability_id"] != manifest_b["capability_id"]


def test_admit_rejects_structurally_invalid_card_reference(tmp_path):
    """Defense in depth (the permissions precedent): the contract encodes
    the reference shape, and the registry independently enforces it —
    a future contract relaxation cannot silently admit garbage cards.

    issued_at shape is annotation-only in the schema (jsonschema does
    not enforce format), so this reference passes the CONTRACT and is
    caught by the registry's own structural validator."""
    registry = make_registry(tmp_path)
    graph = make_graph()
    graph_dig = digest(graph)
    evidence = make_evidence(graph_dig)

    bad_reference = {
        "card_digest": "a" * 64,
        "issued_at": "not-a-date",  # passes the schema, fails the validator
        "schema_version": CARD_SCHEMA_VERSION,
    }
    manifest = make_manifest(
        graph_dig, [evidence["evidence_id"]], evaluation_card=bad_reference
    )
    with pytest.raises(ValueError, match="issued_at"):
        registry.admit(manifest, graph, [evidence])


def test_admit_rejects_contract_invalid_card_reference(tmp_path):
    """The contract itself refuses malformed locators at the door."""
    from verge.contracts import ContractViolation

    registry = make_registry(tmp_path)
    graph = make_graph()
    graph_dig = digest(graph)
    evidence = make_evidence(graph_dig)

    bad_reference = {
        "card_uri": "not-a-uri",  # no scheme: violates the contract pattern
        "issued_at": NOW,
        "schema_version": CARD_SCHEMA_VERSION,
    }
    manifest = make_manifest(
        graph_dig, [evidence["evidence_id"]], evaluation_card=bad_reference
    )
    with pytest.raises(ContractViolation):
        registry.admit(manifest, graph, [evidence])


# -- the promotion gate (designs 2, 3 and 5) -----------------------------------


def test_qualify_blocked_without_card_when_required(tmp_path):
    """(a) require_evaluation_cards=true: candidate→qualified is BLOCKED
    without an evaluation_card reference."""
    registry, capability_id, evidence = admit_without_card(tmp_path, require=True)

    record = make_promotion(
        capability_id, "qualify", "candidate", "qualified",
        [evidence["evidence_id"]],
    )
    with pytest.raises(ValueError, match="evaluation_card"):
        registry.update_authority(record)

    # nothing changed: still a candidate, ledger untouched
    assert registry.get(capability_id)["authority"]["status"] == "candidate"
    assert len(registry.ledger) == 0
    assert registry.ledger.verify() == (True, None)


def test_qualify_allowed_without_card_by_default(tmp_path):
    """(b) default (pilot mode, backward compatible): qualification
    without a card is still allowed."""
    registry, capability_id, evidence = admit_without_card(tmp_path)

    stored = registry.update_authority(
        make_promotion(
            capability_id, "qualify", "candidate", "qualified",
            [evidence["evidence_id"]],
        )
    )
    assert registry.get(capability_id)["authority"]["status"] == "qualified"
    assert stored["record_id"]


def test_qualify_with_present_card_validated_and_evidence_recorded(tmp_path):
    """(c) a present card is accepted, structurally validated, content
    verified when locally available — and the promotion evidence records
    the honest state."""
    card = make_card()
    card_file = write_card(tmp_path, card)
    registry, capability_id, evidence = admit_with_card(
        tmp_path, uri_reference(card_file)
    )

    state = registry.evaluation_card_state(capability_id)
    assert state == {
        "card_required": False,
        "card_present": True,
        "card_structurally_valid": True,
        "card_verified": True,
    }

    stored = registry.update_authority(
        make_promotion(
            capability_id, "qualify", "candidate", "qualified",
            [evidence["evidence_id"]], evaluation_card=state,
        )
    )
    assert registry.get(capability_id)["authority"]["status"] == "qualified"
    # the ledger record carries the honest card evidence
    assert stored["evidence"]["evaluation_card"] == state


def test_card_content_resolved_from_digest_store(tmp_path):
    """A digest-only reference is content-verified when the card is
    deposited in the registry's evaluation-cards store."""
    card = make_card()
    registry, capability_id, evidence = admit_with_card(
        tmp_path, digest_reference(card)
    )
    assert registry.evaluation_card_state(capability_id)["card_verified"] is False

    deposit_card(registry, card)

    state = registry.evaluation_card_state(capability_id)
    assert state["card_verified"] is True
    registry.update_authority(
        make_promotion(
            capability_id, "qualify", "candidate", "qualified",
            [evidence["evidence_id"]], evaluation_card=state,
        )
    )
    assert registry.get(capability_id)["authority"]["status"] == "qualified"


def test_qualify_records_card_verified_false_when_content_unavailable(tmp_path):
    """Honest pilot behavior: content that is not locally available is
    recorded as card_verified: false — never guessed, never fetched."""
    card = make_card()  # referenced by digest, never deposited
    registry, capability_id, evidence = admit_with_card(
        tmp_path, digest_reference(card)
    )

    state = registry.evaluation_card_state(capability_id)
    assert state == {
        "card_required": False,
        "card_present": True,
        "card_structurally_valid": True,
        "card_verified": False,
    }

    # default mode: the transition proceeds, the evidence stays honest
    stored = registry.update_authority(
        make_promotion(
            capability_id, "qualify", "candidate", "qualified",
            [evidence["evidence_id"]], evaluation_card=state,
        )
    )
    assert stored["evidence"]["evaluation_card"]["card_verified"] is False
    assert registry.get(capability_id)["authority"]["status"] == "qualified"


def test_qualify_with_card_blocked_when_required_and_content_missing(tmp_path):
    """Required mode demands more than presence: an unverifiable card
    (content unavailable) still blocks qualification when the flag is
    on — the gate requires a card the registry could validate."""
    card = make_card()
    registry, capability_id, evidence = admit_with_card(
        tmp_path, digest_reference(card), require=True
    )

    state = registry.evaluation_card_state(capability_id)
    assert state["card_verified"] is False

    with pytest.raises(ValueError, match="evaluation_card"):
        registry.update_authority(
            make_promotion(
                capability_id, "qualify", "candidate", "qualified",
                [evidence["evidence_id"]], evaluation_card=state,
            )
        )
    assert registry.get(capability_id)["authority"]["status"] == "candidate"


def test_qualify_refuses_available_but_invalid_card_content(tmp_path):
    """A present card whose content fails light validation is refused —
    accepted-and-validated, never rubber-stamped."""
    invalid_card = make_card(with_construct=False)
    card_file = write_card(tmp_path, invalid_card)
    registry, capability_id, evidence = admit_with_card(
        tmp_path, uri_reference(card_file)
    )

    state = registry.evaluation_card_state(capability_id)
    assert state["card_verified"] is False

    with pytest.raises(ValueError, match="construct"):
        registry.update_authority(
            make_promotion(
                capability_id, "qualify", "candidate", "qualified",
                [evidence["evidence_id"]], evaluation_card=state,
            )
        )
    assert registry.get(capability_id)["authority"]["status"] == "candidate"


def test_required_mode_demands_card_evidence_in_the_record(tmp_path):
    """In required mode the ledger must show the card state: a qualify
    record without honest evaluation_card evidence is refused."""
    card = make_card()
    card_file = write_card(tmp_path, card)
    registry, capability_id, evidence = admit_with_card(
        tmp_path, uri_reference(card_file), require=True
    )

    with pytest.raises(ValueError, match="evaluation_card"):
        registry.update_authority(
            make_promotion(
                capability_id, "qualify", "candidate", "qualified",
                [evidence["evidence_id"]],
            )
        )
    assert registry.get(capability_id)["authority"]["status"] == "candidate"


def test_qualify_refuses_dishonest_card_evidence(tmp_path):
    """The ledger never records card claims the registry cannot
    reproduce: embedded evidence that disagrees with the registry's own
    computation is refused."""
    card = make_card()  # content not locally available
    registry, capability_id, evidence = admit_with_card(
        tmp_path, digest_reference(card)
    )

    lying_state = {
        "card_required": False,
        "card_present": True,
        "card_structurally_valid": True,
        "card_verified": True,  # lie: content is unavailable
    }
    with pytest.raises(ValueError, match="disagree"):
        registry.update_authority(
            make_promotion(
                capability_id, "qualify", "candidate", "qualified",
                [evidence["evidence_id"]], evaluation_card=lying_state,
            )
        )
    assert registry.get(capability_id)["authority"]["status"] == "candidate"


# -- engine + wiring: the config flag flows end to end -------------------------


def test_engine_submit_blocked_at_qualification_when_cards_required(tmp_path):
    """Engine-level (a): with the flag on, the generative lane still
    verifies and admits the candidate, but qualification is refused —
    a clean error result, never an exception."""
    from verge.wiring import build_engine

    wired = build_engine(root=tmp_path, require_evaluation_cards=True)
    result = wired.engine.submit(make_task(), now=NOW, seed=0)

    assert result.status == "error"
    assert "evaluation_card" in result.error

    # the candidate was admitted with its evidence but never qualified
    capabilities = list((tmp_path / "capabilities").glob("*.json"))
    assert len(capabilities) == 1
    manifest = json.loads(capabilities[0].read_text(encoding="utf-8"))
    assert manifest["authority"]["status"] == "candidate"
    assert len(registry_ledger(wired)) == 0  # no qualify record appended


def test_engine_submit_records_honest_absent_card_evidence_by_default(tmp_path):
    """Engine-level (b): default mode keeps the flow working AND the
    qualify ledger record honestly records the absent card state."""
    from verge.wiring import build_engine

    wired = build_engine(root=tmp_path)
    result = wired.engine.submit(make_task(), now=NOW, seed=0)

    assert result.status == "ok"
    assert result.created_capability is True

    qualify_records = [
        r for r in registry_ledger(wired) if r["event_type"] == "qualify"
    ]
    assert len(qualify_records) == 1
    assert qualify_records[0]["evidence"]["evaluation_card"] == {
        "card_required": False,
        "card_present": False,
        "card_structurally_valid": False,
        "card_verified": False,
    }


def registry_ledger(wired) -> list[dict]:
    return list(wired.registry.ledger.iter_records())


def test_wiring_reads_require_evaluation_cards_from_env(tmp_path, monkeypatch):
    from verge.wiring import build_engine

    monkeypatch.delenv("VERGE_REQUIRE_EVALUATION_CARDS", raising=False)
    assert build_engine(root=tmp_path / "r0").registry.require_evaluation_cards is False

    monkeypatch.setenv("VERGE_REQUIRE_EVALUATION_CARDS", "true")
    assert build_engine(root=tmp_path / "r1").registry.require_evaluation_cards is True

    monkeypatch.setenv("VERGE_REQUIRE_EVALUATION_CARDS", "1")
    assert build_engine(root=tmp_path / "r2").registry.require_evaluation_cards is True

    monkeypatch.setenv("VERGE_REQUIRE_EVALUATION_CARDS", "nope")
    assert build_engine(root=tmp_path / "r3").registry.require_evaluation_cards is False

    # an explicit parameter overrides the environment
    monkeypatch.setenv("VERGE_REQUIRE_EVALUATION_CARDS", "true")
    assert build_engine(
        root=tmp_path / "r4", require_evaluation_cards=False
    ).registry.require_evaluation_cards is False


# -- explain_capability (design 4) ---------------------------------------------


def gateway_client(tmp_path):
    from fastapi.testclient import TestClient
    from verge.gateway import create_gateway

    return TestClient(create_gateway(verge_root=tmp_path))


def gateway_call(client, name, args):
    r = client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": name, "arguments": args},
    })
    assert r.status_code == 200
    return json.loads(r.json()["result"]["content"][0]["text"])


def test_explain_capability_surfaces_evaluation_card_and_verification_state(tmp_path):
    """(e) explain_capability includes the card reference and its
    verification state when present."""
    card = make_card()
    card_file = write_card(tmp_path, card)
    registry, capability_id, evidence = admit_with_card(
        tmp_path, uri_reference(card_file)
    )
    state = registry.evaluation_card_state(capability_id)
    registry.update_authority(
        make_promotion(
            capability_id, "qualify", "candidate", "qualified",
            [evidence["evidence_id"]], evaluation_card=state,
        )
    )

    client = gateway_client(tmp_path)
    payload = gateway_call(client, "explain_capability",
                           {"capability_id": capability_id})

    card_view = payload["evaluation_card"]
    assert card_view["reference"] == {
        "card_uri": card_file.as_uri(),
        "issued_at": NOW,
        "schema_version": CARD_SCHEMA_VERSION,
    }
    assert card_view["verification"]["structurally_valid"] is True
    assert card_view["verification"]["content_verified"] is True


def test_explain_capability_reports_unverified_card_honestly(tmp_path):
    """A card whose content is not locally available is explained as
    structurally valid but NOT content-verified — never guessed."""
    card = make_card()  # digest reference, no deposit
    registry, capability_id, evidence = admit_with_card(
        tmp_path, digest_reference(card)
    )
    registry.update_authority(
        make_promotion(
            capability_id, "qualify", "candidate", "qualified",
            [evidence["evidence_id"]],
        )
    )

    client = gateway_client(tmp_path)
    payload = gateway_call(client, "explain_capability",
                           {"capability_id": capability_id})

    verification = payload["evaluation_card"]["verification"]
    assert verification["structurally_valid"] is True
    assert verification["content_verified"] is False


def test_explain_capability_omits_evaluation_card_when_absent(tmp_path):
    """Backward-compatible output shape: cardless capabilities explain
    exactly as before."""
    registry, capability_id, _ = admit_without_card(tmp_path)

    client = gateway_client(tmp_path)
    payload = gateway_call(client, "explain_capability",
                           {"capability_id": capability_id})

    assert "evaluation_card" not in payload
    assert payload["status"] == "candidate"
