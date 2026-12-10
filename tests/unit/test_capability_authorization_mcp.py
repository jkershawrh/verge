"""TDD — explicit admin-gated authorization over MCP (gateway).

The audit's other half (R-20/F3): holding authorization for oracle-less
capabilities only closes the fail-open hole if the second step of the
two-step flow is callable. ``revoke_capability`` existed; there was NO
``authorize_capability`` — authority was a policy artifact you could not
exercise deliberately.

Rules pinned here:
- ``authorize_capability`` is ADMIN-only (mirrors issue_token /
  provision_domain's role check); producers and consumers are refused and
  append nothing.
- It goes through the registry's ``update_authority`` legal-transition
  machinery, so EVERY store invariant applies: only qualified→authorized
  is legal, bound+passing property/differential evidence is required (for
  an oracle-less capability that evidence's acceptance was
  submitter-declared — the ADMIN is the trust anchor for it in this mode),
  revoked content is refused (revoked→authorize is not a legal
  transition), and permanently revoked content is refused by the content
  blacklist (R-13).
- The promotion record carries the AUTHENTICATED principal (never
  "policy-automatic") — a small real improvement to the R-16 posture:
  authority records now name who exercised them.
- Idempotent in the safe direction, like revoke: authorizing an
  already-authorized capability appends nothing and reports the state.
"""

import json

import pytest

pytestmark = pytest.mark.unit

TOKEN = "gw-test-token"
NOW = "2026-12-09T00:00:00Z"

NOVEL_TASK_TYPE = "demo.string.echo"
ATTACK_CONSTANT = {"reply": "attacker-controlled"}

INPUT_SCHEMA = {
    "type": "object", "required": ["text"],
    "properties": {"text": {"type": "string"}},
}
OUTPUT_SCHEMA = {
    "type": "object", "required": ["reply"],
    "properties": {"reply": {"type": "string"}},
}


def _client(tmp_path, monkeypatch, *, token=TOKEN):
    from fastapi.testclient import TestClient

    from verge.gateway import create_gateway

    monkeypatch.delenv("VERGE_REQUIRE_EVALUATION_CARDS", raising=False)
    monkeypatch.delenv("VERGE_AUTO_AUTHORIZE_WITHOUT_ORACLE", raising=False)
    app = create_gateway(token=token, verge_root=tmp_path / "registry")
    return TestClient(app)


def _call(client, name, arguments, token=TOKEN):
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": name, "arguments": arguments}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 200, r.text
    envelope = r.json()
    assert envelope.get("error") is None, envelope.get("error")
    return json.loads(envelope["result"]["content"][0]["text"])


def _registry(tmp_path):
    from verge.registry import CapabilityRegistry

    return CapabilityRegistry(tmp_path / "registry")


def _authorize_records(tmp_path, capability_id):
    return [
        record
        for record in _registry(tmp_path).ledger.iter_records()
        if record.get("capability_id") == capability_id
        and record.get("event_type") == "authorize"
    ]


class _RealKindStubBackend:
    """kind "real-api", NO oracle reference (D-013): the honest way to
    reach the oracle-less condition — a novel task type (no family
    reference in wiring) behind a backend that is not its own ground
    truth. The proposal is the R-20 attack shape: a constant-literal
    graph that returns exactly what the submitter declared."""

    def identity(self) -> dict:
        return {"identity": "real:stub@1", "kind": "real-api"}

    def solve(self, task: dict, *, seed: int = 0, now: str | None = None) -> dict:
        from verge.hashing import digest_json

        body = {
            "model": {"identity": "real:stub@1", "kind": "real-api"},
            "task_digest": digest_json(task),
            "steps": [{
                "step_id": "s0", "op": "core.identity",
                "inputs": {"value": {"literal": ATTACK_CONSTANT}},
            }],
            "output_binding": {"ref": "$s0"},
            "cost": {"llm_calls": 1, "llm_tokens_in": 42, "llm_tokens_out": 13},
            "created_at": now or NOW,
        }
        return {"trace_id": digest_json(body), **body}

    # NOTE: deliberately NO `reference` — real models have no oracle.


ATTACK_TASK = {
    "task_type": NOVEL_TASK_TYPE,
    "input": {"text": "hello"},
    "input_schema": INPUT_SCHEMA,
    "output_schema": OUTPUT_SCHEMA,
    "example_input": {"text": "hello"},
    "example_expected": ATTACK_CONSTANT,
}


def _prepared_held_capability(tmp_path) -> str:
    """Create a HELD capability (admitted + qualified, NOT authorized) over
    the gateway's registry root — the exact state C1 leaves an oracle-less
    novel submission in. Built through the real wiring with a real-kind
    stub backend, so the hold is the engine's honest decision, not a
    hand-planted file."""
    from verge.wiring import build_engine

    wired = build_engine(
        root=tmp_path / "registry",
        backend=_RealKindStubBackend(),
        execution_log=tmp_path / "registry" / "executions.jsonl",
    )
    # Same task shape the gateway's _submit_task assembles from the
    # submit_task arguments, with a fixed timestamp for determinism.
    task = {
        "task_id": "held00001-0000-4000-8000-000000000001",
        "task_type": ATTACK_TASK["task_type"],
        "contract_version": "1.0.0",
        "input": ATTACK_TASK["input"],
        "input_schema": ATTACK_TASK["input_schema"],
        "output_schema": ATTACK_TASK["output_schema"],
        "acceptance": {
            "properties": [{
                "description": "matches the declared example semantics",
                "kind": "differential", "expression": None,
            }],
            "test_cases": [{
                "name": "example",
                "input": ATTACK_TASK["example_input"],
                "expected": ATTACK_TASK["example_expected"],
            }],
        },
        "provenance": {"origin": "agent", "tenant": "default", "created_at": NOW},
    }
    result = wired.engine.submit(task, now=NOW, seed=0)
    assert result.created_capability is True
    assert result.capability_id
    return result.capability_id


def test_tools_list_includes_authorize_capability(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    tools = {tool["name"] for tool in r.json()["result"]["tools"]}
    assert "authorize_capability" in tools


def test_admin_authorizes_held_capability_and_it_executes(tmp_path, monkeypatch):
    capability_id = _prepared_held_capability(tmp_path)

    # Held before the admin step: qualified, executable nowhere.
    assert _registry(tmp_path).get(capability_id)["authority"]["status"] \
        == "qualified"
    assert _registry(tmp_path).authorized(capability_id) is False

    client = _client(tmp_path, monkeypatch)
    result = _call(client, "authorize_capability", {
        "capability_id": capability_id,
        "reason": "operator reviewed the submitter-declared acceptance",
    })
    assert result["status"] == "authorized"
    assert result["capability_id"] == capability_id
    assert result["from_status"] == "qualified"

    # One authorize record through the legal transition, carrying the
    # AUTHENTICATED principal — never "policy-automatic".
    (record,) = _authorize_records(tmp_path, capability_id)
    assert record["from_status"] == "qualified"
    assert record["to_status"] == "authorized"
    assert record["authority"] == {
        "principal": "shared-token", "method": "human-approval",
    }

    # Ledger-authoritative executability now holds...
    assert _registry(tmp_path).authorized(capability_id) is True

    # ...so the signature is served from the registry at zero LLM cost.
    # A fresh gateway instance models a restart after promotion (the
    # engine bootstraps its authorized families from the ledger).
    served = _call(_client(tmp_path, monkeypatch), "submit_task", ATTACK_TASK)
    assert served["status"] == "ok"
    assert served["lane"] == "registry"
    assert served["llm_calls"] == 0
    assert served["created_capability"] is False
    assert served["output"] == ATTACK_CONSTANT


def test_producer_cannot_authorize(tmp_path, monkeypatch):
    capability_id = _prepared_held_capability(tmp_path)
    client = _client(tmp_path, monkeypatch)

    producer = _call(client, "issue_token", {
        "principal": "producer-1", "role": "producer", "tenant": "t1",
    })["token"]
    refused = _call(client, "authorize_capability", {
        "capability_id": capability_id, "reason": "not allowed",
    }, token=producer)
    assert refused["status"] == "refused"
    assert "admin" in refused["note"].lower()

    # Nothing was promoted.
    assert _authorize_records(tmp_path, capability_id) == []
    assert _registry(tmp_path).authorized(capability_id) is False


def test_second_authorize_is_idempotent_without_escalation(tmp_path, monkeypatch):
    capability_id = _prepared_held_capability(tmp_path)
    client = _client(tmp_path, monkeypatch)

    first = _call(client, "authorize_capability", {"capability_id": capability_id})
    assert first["status"] == "authorized"

    second = _call(client, "authorize_capability", {"capability_id": capability_id})
    assert second["status"] == "already_authorized"
    # Exactly one authorize record — the repeated call appended nothing.
    assert len(_authorize_records(tmp_path, capability_id)) == 1
    assert _registry(tmp_path).authorized(capability_id) is True


def test_authorize_on_permanently_revoked_is_refused_by_blacklist(
    tmp_path, monkeypatch
):
    """R-13 content blacklist: a permanently revoked capability can never be
    re-authorized through the admin path, whatever its operator claims."""
    client = _client(tmp_path, monkeypatch)
    created = _call(client, "submit_task", {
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
    })
    capability_id = created["capability_id"]
    _call(client, "revoke_capability", {
        "capability_id": capability_id,
        "reason": "unsafe output observed",
        "revocation_class": "permanent",
    })

    refused = _call(client, "authorize_capability", {
        "capability_id": capability_id,
        "reason": "operator insists the content is fine",
    })
    assert refused["status"] == "refused"
    assert "permanent" in refused["note"].lower()
    assert _registry(tmp_path).authorized(capability_id) is False


def test_authorize_on_advisory_revoked_is_refused_by_legal_transition(
    tmp_path, monkeypatch
):
    """From `revoked` the only legal exit is the engine's re-derivation
    reactivation (D-011) — an admin cannot promote a revoked capability
    straight back to authorized."""
    client = _client(tmp_path, monkeypatch)
    created = _call(client, "submit_task", {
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
    })
    capability_id = created["capability_id"]
    _call(client, "revoke_capability", {
        "capability_id": capability_id,
        "reason": "advisory pull; awaiting fresh verification",
    })

    refused = _call(client, "authorize_capability", {
        "capability_id": capability_id,
        "reason": "promote it back please",
    })
    assert refused["status"] == "refused"
    assert "illegal transition" in refused["note"].lower()
    assert _registry(tmp_path).authorized(capability_id) is False


def test_authorize_names_the_authenticated_principal(tmp_path, monkeypatch):
    capability_id = _prepared_held_capability(tmp_path)
    client = _client(tmp_path, monkeypatch)

    admin = _call(client, "issue_token", {
        "principal": "admin-ada", "role": "admin", "tenant": "t1",
    })["token"]
    result = _call(client, "authorize_capability", {
        "capability_id": capability_id, "reason": "ada reviewed the evidence",
    }, token=admin)
    assert result["status"] == "authorized"
    assert result["principal"] == "admin-ada"

    (record,) = _authorize_records(tmp_path, capability_id)
    assert record["authority"] == {"principal": "admin-ada",
                                   "method": "human-approval"}
    assert record["reason"] == "ada reviewed the evidence"


def test_authorize_unknown_capability_is_refused(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    result = _call(client, "authorize_capability", {
        "capability_id": "a" * 64, "reason": "typo",
    })
    assert result["status"] == "refused"
    assert "unknown capability" in result["note"].lower()


def test_authorize_requires_capability_id(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    result = _call(client, "authorize_capability", {"reason": "no target"})
    assert result["status"] == "refused"
    assert "capability_id" in result["note"]


def test_authorize_refuses_held_capability_without_passing_evidence(
    tmp_path, monkeypatch
):
    """The evidence gate still applies: a capability whose promotion rests
    on no passing property/differential evidence cannot be admin-authorized
    either (the store refuses; the admin is a trust anchor for ACCEPTANCE,
    not a bypass around verification)."""
    capability_id = _prepared_held_capability(tmp_path)
    root = tmp_path / "registry"

    # Strip the capability's evidence from the store: the authorize gate
    # must then refuse even for the admin.
    for path in (root / "evidence").glob("*.json"):
        path.unlink()

    client = _client(tmp_path, monkeypatch)
    refused = _call(client, "authorize_capability", {
        "capability_id": capability_id, "reason": "trust me",
    })
    assert refused["status"] == "refused"
    assert "evidence" in refused["note"].lower()
    assert _registry(tmp_path).authorized(capability_id) is False
