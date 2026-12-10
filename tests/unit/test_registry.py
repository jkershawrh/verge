"""TDD — the content-addressed capability registry (verge.registry).

Red-first discipline: every test here was written and observed failing
before ``verge.registry`` existed.

Fixtures are built inline from the golden contract examples
(contracts/examples/*.valid.json) with REAL digests recomputed via
verge.hashing — no hardcoded fake hex survives the binding checks.

Coverage map (normative for this module):
- golden capability+graph+evidence round-trips through admit/get
- tampered capability_id rejected (content-addressing tamper detection)
- side-effecting permissions rejected at the door
- find_by_signature exact match + negative (different schema digest)
- full lifecycle candidate -> qualified -> authorized -> revoked with
  ledger records
- EVERY illegal transition rejected
- authorize WITHOUT passing evidence rejected (L7: verification is
  separate from authorization; evidence must exist)
- authorize re-verifies each referenced evidence record's CONTENT DIGEST
  at decision time — a post-storage tamper (verdict flip) is refused as
  tampering, not treated as authority (R-15 partial)
- get() re-verifies the manifest's capability_id binding on every read,
  the same discipline as get_graph's content digest (R-15 partial)
- revoked capability reports authorized() == False
- semantic_candidates ranks an exact task_type match first (advisory only)
- idempotent admit returns the same id
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

EXAMPLES = Path(__file__).resolve().parents[2] / "contracts" / "examples"

STATUSES = ["candidate", "qualified", "authorized", "revoked", "expired"]
EVENTS = ["qualify", "authorize", "revoke", "expire", "reactivate"]

LEGAL_TRANSITIONS = {
    ("candidate", "qualify", "qualified"),
    ("qualified", "authorize", "authorized"),
    ("candidate", "revoke", "revoked"),
    ("qualified", "revoke", "revoked"),
    ("authorized", "revoke", "revoked"),
    ("qualified", "expire", "expired"),
    ("authorized", "expire", "expired"),
    ("revoked", "reactivate", "candidate"),
}

ILLEGAL_TRANSITIONS = [
    (from_status, event, to_status)
    for from_status in STATUSES
    for event in EVENTS
    for to_status in STATUSES
    if (from_status, event, to_status) not in LEGAL_TRANSITIONS
]

LEDGER_LEN_FOR_STATUS = {
    "candidate": 0,
    "qualified": 1,
    "authorized": 2,
    "revoked": 1,
    "expired": 2,
}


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


def make_evidence(
    graph_digest: str,
    *,
    kind: str = "property",
    verdict: str = "pass",
    capability_id: str | None = None,
) -> dict:
    evidence = load_example("verification-evidence.valid.json")
    evidence["capability_id"] = capability_id
    evidence["graph_ref"] = graph_digest
    evidence["kind"] = kind
    evidence["verdict"] = verdict
    evidence["evidence_id"] = compute_id(evidence, "evidence_id")
    return evidence


def make_manifest(
    graph_digest: str,
    evidence_ids=(),
    *,
    name: str = "normalize email list",
    task_type: str = "data.string.normalize_email_list",
    description: str = "Trims and lowercases every email in the input list.",
    status: str = "candidate",
    input_schema: dict | None = None,
    output_schema: dict | None = None,
) -> dict:
    manifest = load_example("capability-manifest.valid.json")
    if input_schema is not None:
        manifest["input_schema"] = input_schema
    if output_schema is not None:
        manifest["output_schema"] = output_schema
    manifest["name"] = name
    manifest["semantics"]["description"] = description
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
            "recorded_at": "2026-10-21T00:00:00Z",
        }
        for evidence_id in evidence_ids
    ]
    manifest["authority"] = {"status": status, "promotion_events": []}
    manifest["capability_id"] = compute_id(manifest, "capability_id")
    return manifest


def make_promotion(
    capability_id: str,
    event_type: str,
    from_status: str,
    to_status: str,
    evidence_ids=(),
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
    record["reason"] = f"{event_type}: {from_status} -> {to_status}"
    record["record_id"] = compute_id(record, "record_id")
    return record


def make_registry(tmp_path):
    from verge.registry.store import CapabilityRegistry

    return CapabilityRegistry(tmp_path)


def build_capability(
    *,
    name: str = "normalize email list",
    task_type: str = "data.string.normalize_email_list",
    description: str = "Trims and lowercases every email in the input list.",
    output_schema: dict | None = None,
):
    graph = make_graph()
    graph_digest = digest(graph)
    evidence = make_evidence(graph_digest)
    manifest = make_manifest(
        graph_digest,
        [evidence["evidence_id"]],
        name=name,
        task_type=task_type,
        description=description,
        output_schema=output_schema,
    )
    return manifest, graph, [evidence]


def admit_capability(tmp_path, **kwargs):
    registry = make_registry(tmp_path)
    manifest, graph, evidence = build_capability(**kwargs)
    capability_id = registry.admit(manifest, graph, evidence)
    return registry, capability_id, manifest, graph, evidence


def capability_in_status(
    tmp_path,
    status: str,
    *,
    evidence_kind: str = "property",
    evidence_verdict: str = "pass",
):
    """Registry + capability_id with the capability already at ``status``."""
    registry = make_registry(tmp_path)
    graph = make_graph()
    graph_digest = digest(graph)
    evidence = make_evidence(
        graph_digest, kind=evidence_kind, verdict=evidence_verdict
    )
    manifest = make_manifest(graph_digest, [evidence["evidence_id"]])
    capability_id = registry.admit(manifest, graph, [evidence])
    evidence_id = evidence["evidence_id"]

    if status in ("qualified", "authorized", "expired"):
        registry.update_authority(
            make_promotion(capability_id, "qualify", "candidate", "qualified", [evidence_id])
        )
    if status == "authorized":
        registry.update_authority(
            make_promotion(capability_id, "authorize", "qualified", "authorized", [evidence_id])
        )
    if status == "revoked":
        registry.update_authority(
            make_promotion(capability_id, "revoke", "candidate", "revoked", [evidence_id])
        )
    if status == "expired":
        registry.update_authority(
            make_promotion(capability_id, "expire", "qualified", "expired", [evidence_id])
        )

    assert registry.get(capability_id)["authority"]["status"] == status
    return registry, capability_id, evidence


# -- admit / get / get_graph -------------------------------------------------


def test_admit_golden_roundtrip(tmp_path):
    registry, capability_id, manifest, graph, evidence = admit_capability(tmp_path)

    assert capability_id == manifest["capability_id"]
    assert registry.get(capability_id) == manifest
    assert registry.get_graph(digest(graph)) == graph
    assert registry.get("e" * 64) is None
    assert registry.get_graph("e" * 64) is None

    # normative storage layout
    assert (tmp_path / "capabilities" / f"{capability_id}.json").is_file()
    assert (tmp_path / "graphs" / f"{digest(graph)}.json").is_file()
    assert (tmp_path / "evidence" / f"{evidence[0]['evidence_id']}.json").is_file()
    assert (tmp_path / "ledger").is_dir()


def test_admit_is_idempotent(tmp_path):
    registry = make_registry(tmp_path)
    manifest, graph, evidence = build_capability()

    first = registry.admit(manifest, graph, evidence)
    second = registry.admit(manifest, graph, evidence)

    assert first == second == manifest["capability_id"]
    assert len(list((tmp_path / "capabilities").glob("*.json"))) == 1


def test_admit_rejects_contract_invalid_manifest(tmp_path):
    from verge.contracts import ContractViolation

    registry = make_registry(tmp_path)
    bad_manifest = load_example("capability-manifest.invalid.json")
    with pytest.raises(ContractViolation):
        registry.admit(bad_manifest, make_graph(), [])


def test_admit_rejects_contract_invalid_graph(tmp_path):
    from verge.contracts import ContractViolation

    registry = make_registry(tmp_path)
    graph = make_graph()
    manifest = make_manifest(digest(graph), [])
    with pytest.raises(ContractViolation):
        registry.admit(manifest, load_example("graph.invalid.json"), [])


def test_admit_rejects_contract_invalid_evidence(tmp_path):
    from verge.contracts import ContractViolation

    registry = make_registry(tmp_path)
    graph = make_graph()
    manifest = make_manifest(digest(graph), [])
    bad_evidence = load_example("verification-evidence.invalid.json")
    with pytest.raises(ContractViolation):
        registry.admit(manifest, graph, [bad_evidence])


def test_admit_rejects_graph_ref_mismatch(tmp_path):
    registry = make_registry(tmp_path)
    graph = make_graph()
    manifest = make_manifest("9" * 64, [])  # declares a wrong graph_ref
    with pytest.raises(ValueError, match="graph_ref"):
        registry.admit(manifest, graph, [])


def test_admit_rejects_tampered_capability_id(tmp_path):
    registry = make_registry(tmp_path)
    graph = make_graph()
    manifest = make_manifest(digest(graph), [])
    manifest["name"] = "tampered after signing"  # body no longer matches id
    with pytest.raises(ValueError, match="capability_id"):
        registry.admit(manifest, graph, [])


def test_admit_rejects_tampered_evidence_id(tmp_path):
    registry = make_registry(tmp_path)
    graph = make_graph()
    evidence = make_evidence(digest(graph))
    evidence["verdict"] = "fail"  # body no longer matches evidence_id
    manifest = make_manifest(digest(graph), [evidence["evidence_id"]])
    with pytest.raises(ValueError, match="evidence_id"):
        registry.admit(manifest, graph, [evidence])


def test_get_refuses_manifest_that_stopped_matching_its_id(tmp_path):
    """R-15 (partial): get() re-verifies the manifest's capability_id
    binding on every read — the same discipline as get_graph's content
    digest. A stored manifest whose declared id no longer matches the
    content address it was requested under (an id-field tamper, or a file
    swapped under another capability's name) is never served; callers
    treat the refusal as unknown and fail closed everywhere."""
    registry, capability_id, manifest, graph, evidence = admit_capability(tmp_path)

    # Sanity: the honest file is served.
    assert registry.get(capability_id) == manifest

    # Tamper AFTER storage: rewrite the declared id field in place.
    path = tmp_path / "capabilities" / f"{capability_id}.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    stored["capability_id"] = "f" * 64
    path.write_text(json.dumps(stored))

    # Refused on read (graph-not-found discipline: None, never served).
    assert registry.get(capability_id) is None
    # Fail-closed downstream: never executable, never promotable.
    assert registry.authorized(capability_id) is False
    with pytest.raises(ValueError, match="unknown capability"):
        registry.update_authority(
            make_promotion(capability_id, "qualify", "candidate", "qualified")
        )


def test_admit_rejects_side_effecting_permissions(tmp_path):
    from verge.contracts import ContractViolation

    registry = make_registry(tmp_path)
    # the golden invalid manifest is exactly the side-effecting case:
    # side_effects 'filesystem' + filesystem true — rejected at the door
    side_effecting = load_example("capability-manifest.invalid.json")
    with pytest.raises(ContractViolation):
        registry.admit(side_effecting, make_graph(), [])


def test_admit_rejects_non_candidate_status(tmp_path):
    registry = make_registry(tmp_path)
    graph = make_graph()
    manifest = make_manifest(digest(graph), [], status="qualified")
    with pytest.raises(ValueError, match="candidate"):
        registry.admit(manifest, graph, [])


# -- find_by_signature ---------------------------------------------------------


def test_find_by_signature_exact_match(tmp_path):
    registry, capability_id, manifest, _, _ = admit_capability(tmp_path)

    found = registry.find_by_signature(
        "data.string.normalize_email_list",
        manifest["input_schema"],
        manifest["output_schema"],
    )
    assert [m["capability_id"] for m in found] == [capability_id]
    assert found[0] == manifest


def test_find_by_signature_negative_different_output_schema(tmp_path):
    registry, _, manifest, _, _ = admit_capability(tmp_path)

    found = registry.find_by_signature(
        "data.string.normalize_email_list",
        manifest["input_schema"],
        {"type": "object"},  # different digest
    )
    assert found == []


def test_find_by_signature_negative_different_task_type(tmp_path):
    registry, _, manifest, _, _ = admit_capability(tmp_path)

    found = registry.find_by_signature(
        "data.string.dedupe_list",
        manifest["input_schema"],
        manifest["output_schema"],
    )
    assert found == []


def test_find_by_signature_returns_any_status(tmp_path):
    # filtering by status is the caller's job
    registry, capability_id, manifest, _, evidence = admit_capability(tmp_path)
    registry.update_authority(
        make_promotion(
            capability_id, "qualify", "candidate", "qualified", [evidence[0]["evidence_id"]]
        )
    )
    registry.update_authority(
        make_promotion(capability_id, "revoke", "qualified", "revoked")
    )

    found = registry.find_by_signature(
        "data.string.normalize_email_list",
        manifest["input_schema"],
        manifest["output_schema"],
    )
    assert [m["capability_id"] for m in found] == [capability_id]
    assert found[0]["authority"]["status"] == "revoked"


def test_find_by_signature_distinguishes_schema_digests(tmp_path):
    # same task_type, different output schema -> different capability, both found
    registry = make_registry(tmp_path)
    manifest_a, graph, evidence = build_capability()
    manifest_b, _, _ = build_capability(
        name="sorted email list",
        output_schema={
            "type": "object",
            "required": ["sorted"],
            "properties": {"sorted": {"type": "array", "items": {"type": "string"}}},
        },
    )
    registry.admit(manifest_a, graph, evidence)
    registry.admit(manifest_b, graph, evidence)

    found_b = registry.find_by_signature(
        "data.string.normalize_email_list",
        manifest_b["input_schema"],
        manifest_b["output_schema"],
    )
    assert [m["capability_id"] for m in found_b] == [manifest_b["capability_id"]]


# -- update_authority: lifecycle -----------------------------------------------


def test_full_lifecycle_candidate_qualified_authorized_revoked(tmp_path):
    registry, capability_id, manifest, _, evidence = admit_capability(tmp_path)
    passing_id = evidence[0]["evidence_id"]
    assert registry.get(capability_id)["authority"]["status"] == "candidate"
    assert registry.authorized(capability_id) is False

    qualified = registry.update_authority(
        make_promotion(capability_id, "qualify", "candidate", "qualified", [passing_id])
    )
    assert qualified["chain"]["index"] == 0
    assert qualified["record_id"] == compute_id(
        {k: v for k, v in qualified.items() if k != "chain"}, "record_id"
    )
    assert registry.get(capability_id)["authority"]["status"] == "qualified"
    assert registry.authorized(capability_id) is False

    authorized = registry.update_authority(
        make_promotion(capability_id, "authorize", "qualified", "authorized", [passing_id])
    )
    assert authorized["chain"]["index"] == 1
    assert authorized["chain"]["prev_hash"] == qualified["chain"]["hash"]
    assert registry.authorized(capability_id) is True

    revoked = registry.update_authority(
        make_promotion(capability_id, "revoke", "authorized", "revoked")
    )
    assert revoked["chain"]["index"] == 2
    assert registry.authorized(capability_id) is False
    assert registry.get(capability_id)["authority"]["status"] == "revoked"

    # the ledger is the source of truth: three chained records, all valid
    records = list(registry.ledger.iter_records())
    assert [record["event_type"] for record in records] == [
        "qualify",
        "authorize",
        "revoke",
    ]
    assert [record["chain"]["index"] for record in records] == [0, 1, 2]
    assert records[2]["chain"]["prev_hash"] == records[1]["chain"]["hash"]
    assert registry.ledger.verify() == (True, None)

    # the manifest projection carries the promotion events with record refs
    projection = registry.get(capability_id)
    events = projection["authority"]["promotion_events"]
    assert [event["event_type"] for event in events] == [
        "qualify",
        "authorize",
        "revoke",
    ]
    assert all(len(event["record_ref"]) == 64 for event in events)

    # ledger lives at the normative path
    ledger_path = tmp_path / "ledger" / "promotion.jsonl"
    assert ledger_path.is_file()
    assert len(ledger_path.read_text(encoding="utf-8").splitlines()) == 3


@pytest.mark.parametrize(
    "from_status,event_type,to_status", sorted(LEGAL_TRANSITIONS)
)
def test_every_legal_transition_applies(tmp_path, from_status, event_type, to_status):
    registry, capability_id, evidence = capability_in_status(tmp_path, from_status)
    record = make_promotion(
        capability_id, event_type, from_status, to_status, [evidence["evidence_id"]]
    )

    stored = registry.update_authority(record)

    assert registry.get(capability_id)["authority"]["status"] == to_status
    assert stored["record_id"] == record["record_id"]
    assert registry.ledger.verify() == (True, None)
    events = registry.get(capability_id)["authority"]["promotion_events"]
    assert events[-1]["event_type"] == event_type
    assert events[-1]["record_ref"] == record["record_id"]


@pytest.mark.parametrize(
    "from_status,event_type,to_status", ILLEGAL_TRANSITIONS
)
def test_every_illegal_transition_rejected(
    tmp_path, from_status, event_type, to_status
):
    registry, capability_id, evidence = capability_in_status(tmp_path, from_status)
    record = make_promotion(
        capability_id, event_type, from_status, to_status, [evidence["evidence_id"]]
    )

    with pytest.raises(ValueError, match="illegal transition"):
        registry.update_authority(record)

    # nothing changed: status untouched, nothing appended to the ledger
    assert registry.get(capability_id)["authority"]["status"] == from_status
    assert len(registry.ledger) == LEDGER_LEN_FOR_STATUS[from_status]
    assert registry.ledger.verify() == (True, None)


def test_update_authority_rejects_from_status_mismatch(tmp_path):
    # the tuple is legal, but the record's from_status does not match reality
    registry, capability_id, evidence = capability_in_status(tmp_path, "qualified")
    record = make_promotion(
        capability_id, "qualify", "candidate", "qualified", [evidence["evidence_id"]]
    )
    with pytest.raises(ValueError, match="illegal transition"):
        registry.update_authority(record)
    assert registry.get(capability_id)["authority"]["status"] == "qualified"


def test_update_authority_rejects_contract_invalid_record(tmp_path):
    from verge.contracts import ContractViolation

    registry, capability_id, _, _, _ = admit_capability(tmp_path)
    bad_record = load_example("promotion-record.invalid.json")  # to_status 'omnipotent'
    bad_record["capability_id"] = capability_id
    with pytest.raises(ContractViolation):
        registry.update_authority(bad_record)


def test_update_authority_rejects_tampered_record_id(tmp_path):
    registry, capability_id, _, _, evidence = admit_capability(tmp_path)
    record = make_promotion(
        capability_id, "qualify", "candidate", "qualified", [evidence[0]["evidence_id"]]
    )
    record["reason"] = "tampered after signing"
    with pytest.raises(ValueError, match="record_id"):
        registry.update_authority(record)


def test_update_authority_rejects_unknown_capability(tmp_path):
    registry = make_registry(tmp_path)
    record = make_promotion("e" * 64, "qualify", "candidate", "qualified")
    with pytest.raises(ValueError, match="unknown capability"):
        registry.update_authority(record)


# -- update_authority: the authorization gate (L7) ------------------------------


def test_authorize_without_any_evidence_rejected(tmp_path):
    registry, capability_id, _ = capability_in_status(tmp_path, "qualified")
    record = make_promotion(capability_id, "authorize", "qualified", "authorized")

    with pytest.raises(ValueError, match="evidence"):
        registry.update_authority(record)

    assert registry.get(capability_id)["authority"]["status"] == "qualified"
    assert registry.authorized(capability_id) is False
    assert len(registry.ledger) == 1  # nothing appended


def test_authorize_with_unknown_evidence_rejected(tmp_path):
    registry, capability_id, _ = capability_in_status(tmp_path, "qualified")
    record = make_promotion(
        capability_id, "authorize", "qualified", "authorized", ["f" * 64]
    )
    with pytest.raises(ValueError, match="evidence"):
        registry.update_authority(record)
    assert registry.authorized(capability_id) is False


def test_authorize_with_only_static_evidence_rejected(tmp_path):
    # passing 'static' evidence is not enough: authorization requires
    # passing property or differential evidence
    registry, capability_id, evidence = capability_in_status(
        tmp_path, "qualified", evidence_kind="static", evidence_verdict="pass"
    )
    record = make_promotion(
        capability_id, "authorize", "qualified", "authorized", [evidence["evidence_id"]]
    )
    with pytest.raises(ValueError, match="evidence"):
        registry.update_authority(record)
    assert registry.authorized(capability_id) is False


def test_authorize_with_failing_property_evidence_rejected(tmp_path):
    registry, capability_id, evidence = capability_in_status(
        tmp_path, "qualified", evidence_kind="property", evidence_verdict="fail"
    )
    record = make_promotion(
        capability_id, "authorize", "qualified", "authorized", [evidence["evidence_id"]]
    )
    with pytest.raises(ValueError, match="evidence"):
        registry.update_authority(record)
    assert registry.authorized(capability_id) is False


def test_authorize_with_passing_differential_evidence_succeeds(tmp_path):
    registry, capability_id, evidence = capability_in_status(
        tmp_path, "qualified", evidence_kind="differential", evidence_verdict="pass"
    )
    record = make_promotion(
        capability_id, "authorize", "qualified", "authorized", [evidence["evidence_id"]]
    )
    registry.update_authority(record)
    assert registry.authorized(capability_id) is True


def test_authorize_with_untampered_passing_property_evidence_succeeds(tmp_path):
    """Control for the tamper test below: a genuinely passing property
    record (binding intact) still authorizes — re-verification must catch
    tampering, never over-block honest evidence."""
    registry, capability_id, evidence = capability_in_status(
        tmp_path, "qualified", evidence_kind="property", evidence_verdict="pass"
    )
    record = make_promotion(
        capability_id, "authorize", "qualified", "authorized", [evidence["evidence_id"]]
    )
    registry.update_authority(record)
    assert registry.authorized(capability_id) is True


def test_authorize_refuses_tampered_evidence_content(tmp_path):
    """R-15 (partial): evidence integrity AT THE AUTHORIZATION DECISION.

    Evidence records are binding-checked when WRITTEN (admit /
    record_evidence), but the authorize gate used to trust the stored file
    afterwards: flipping a stored verdict from 'fail' to 'pass' — without
    recomputing the evidence_id the body digests to — made the gate pass
    and authorized the capability. The digest chain that get_graph
    re-verifies on every read must be re-verified here too, before any
    evidence record is treated as authorizing.
    """
    registry, capability_id, evidence = capability_in_status(
        tmp_path, "qualified", evidence_kind="property", evidence_verdict="fail"
    )

    # Tamper AFTER storage: rewrite the stored file's verdict in place.
    path = tmp_path / "evidence" / f"{evidence['evidence_id']}.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["verdict"] == "fail"
    stored["verdict"] = "pass"
    path.write_text(json.dumps(stored))

    record = make_promotion(
        capability_id, "authorize", "qualified", "authorized", [evidence["evidence_id"]]
    )
    with pytest.raises(ValueError, match="tamper"):
        registry.update_authority(record)

    assert registry.get(capability_id)["authority"]["status"] == "qualified"
    assert registry.authorized(capability_id) is False
    assert len(registry.ledger) == 1  # the qualify record only — nothing appended


def test_revoked_capability_is_not_authorized(tmp_path):
    registry, capability_id, _ = capability_in_status(tmp_path, "revoked")
    assert registry.get(capability_id)["authority"]["status"] == "revoked"
    assert registry.authorized(capability_id) is False
    assert registry.authorized("f" * 64) is False


# -- record_evidence ------------------------------------------------------------


def test_record_evidence_stores_and_enables_authorization(tmp_path):
    registry, capability_id, manifest, graph, _ = admit_capability(tmp_path)

    extra = make_evidence(
        digest(graph), kind="differential", verdict="pass", capability_id=capability_id
    )
    evidence_id = registry.record_evidence(extra)

    assert evidence_id == extra["evidence_id"]
    stored = json.loads(
        (tmp_path / "evidence" / f"{evidence_id}.json").read_text(encoding="utf-8")
    )
    assert stored == extra

    # a capability can be authorized resting on evidence recorded after admit
    registry.update_authority(
        make_promotion(capability_id, "qualify", "candidate", "qualified", [evidence_id])
    )
    registry.update_authority(
        make_promotion(capability_id, "authorize", "qualified", "authorized", [evidence_id])
    )
    assert registry.authorized(capability_id) is True


def test_record_evidence_rejects_contract_violation(tmp_path):
    from verge.contracts import ContractViolation

    registry = make_registry(tmp_path)
    bad_evidence = load_example("verification-evidence.invalid.json")
    with pytest.raises(ContractViolation):
        registry.record_evidence(bad_evidence)


def test_record_evidence_rejects_tampered_evidence_id(tmp_path):
    registry = make_registry(tmp_path)
    evidence = make_evidence(digest(make_graph()))
    evidence["kind"] = "static"  # body no longer matches evidence_id
    with pytest.raises(ValueError, match="evidence_id"):
        registry.record_evidence(evidence)


# -- semantic_candidates (advisory) ----------------------------------------------


def test_semantic_candidates_ranks_exact_match_first(tmp_path):
    from verge.registry.search import semantic_candidates

    registry = make_registry(tmp_path)
    graph = make_graph()
    graph_digest = digest(graph)
    evidence = make_evidence(graph_digest)

    exact = make_manifest(
        graph_digest,
        [evidence["evidence_id"]],
        name="normalize email list",
        task_type="data.string.normalize_email_list",
    )
    other = make_manifest(
        graph_digest,
        [evidence["evidence_id"]],
        name="dedupe string list",
        task_type="data.string.dedupe_list",
        description="Removes duplicate strings from a list.",
        output_schema={
            "type": "object",
            "required": ["deduped"],
            "properties": {"deduped": {"type": "array", "items": {"type": "string"}}},
        },
    )
    registry.admit(exact, graph, [evidence])
    registry.admit(other, graph, [evidence])

    results = semantic_candidates(
        registry, "data.string.normalize_email_list", "normalize email list"
    )

    assert len(results) == 2
    assert results[0][0]["capability_id"] == exact["capability_id"]
    assert results[0][1] > results[1][1]


def test_semantic_candidates_respects_limit(tmp_path):
    from verge.registry.search import semantic_candidates

    registry = make_registry(tmp_path)
    graph = make_graph()
    graph_digest = digest(graph)
    evidence = make_evidence(graph_digest)
    for name, task_type in (
        ("normalize email list", "data.string.normalize_email_list"),
        ("dedupe string list", "data.string.dedupe_list"),
        ("reverse string list", "data.string.reverse_list"),
    ):
        manifest = make_manifest(
            graph_digest, [evidence["evidence_id"]], name=name, task_type=task_type
        )
        registry.admit(manifest, graph, [evidence])

    results = semantic_candidates(registry, "data.string.normalize", "strings", limit=2)
    assert len(results) == 2
    assert all(isinstance(score, float) for _, score in results)


def test_semantic_candidates_no_overlap_returns_empty(tmp_path):
    from verge.registry.search import semantic_candidates

    registry, _, _, _, _ = admit_capability(tmp_path)
    results = semantic_candidates(
        registry, "image.classify.cat", "feline detection"
    )
    assert results == []
