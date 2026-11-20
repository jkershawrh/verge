"""TDD — capability revocation over MCP (gateway).

Found live in the onboarding validation gate (governed-ai-platform,
2026-11-06): a capability's acceptance criteria were revised, the task was
resubmitted with the same task_type and schemas, and the engine served the
OLD authorized capability — ``created_capability: false`` — because the
registry matches on task_type + schema digests. The revocation machinery
already exists in the registry (``update_authority``, ``revocation_class``,
the ledger), but it was not exposed over MCP, so a pilot team had no way to
pull a superseded capability from execution and force re-qualification.

Rules pinned here:
- ``revoke_capability``: admin or producer principals only; the ledger
  records who revoked, why, and the revocation class.
- A revoked capability is impossible to execute: the next submission for the
  same signature does NOT take the registry lane.
- Revoking an already-revoked capability is idempotent — one ledger record,
  and the existing class is reported (no silent class escalation).
- Unknown capabilities and missing reasons are refused cleanly.
- ``revocation_class`` defaults to ``advisory``; ``permanent`` is recorded
  and replayable from the ledger (content blacklist, R-13).
"""

import json

import pytest

pytestmark = pytest.mark.unit

TOKEN = "gw-test-token"


def _client(tmp_path, monkeypatch, *, token=TOKEN):
    from fastapi.testclient import TestClient

    from verge.gateway import create_gateway

    monkeypatch.delenv("VERGE_REQUIRE_EVALUATION_CARDS", raising=False)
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


def _registry(tmp_path):
    from verge.registry import CapabilityRegistry

    return CapabilityRegistry(tmp_path / "registry")


def _revoke_records(tmp_path, capability_id):
    return [
        record
        for record in _registry(tmp_path).ledger.iter_records()
        if record.get("capability_id") == capability_id
        and record.get("event_type") == "revoke"
    ]


def test_tools_list_includes_revoke_capability(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    tools = {tool["name"] for tool in r.json()["result"]["tools"]}
    assert "revoke_capability" in tools


def test_revoke_authorized_capability_blocks_registry_execution(
    tmp_path, monkeypatch
):
    client = _client(tmp_path, monkeypatch)
    created = _call(client, "submit_task", TASK)
    assert created["created_capability"] is True
    capability_id = created["capability_id"]

    revoked = _call(client, "revoke_capability", {
        "capability_id": capability_id,
        "reason": "acceptance criteria revised; superseded capability",
    })
    assert revoked["status"] == "revoked"
    assert revoked["capability_id"] == capability_id
    assert revoked["revocation_class"] == "advisory"

    detail = _call(client, "get_capability", {"capability_id": capability_id})
    assert detail["status"] == "revoked"

    # A revoked capability must be impossible to execute: the signature
    # match no longer serves it, so the task is regenerated instead.
    again = _call(client, "submit_task", TASK)
    assert again["status"] == "ok"
    assert again["lane"] == "generative"
    assert again["created_capability"] is True
    # The old capability stays revoked regardless of the new admission.
    assert _call(
        client, "get_capability", {"capability_id": capability_id}
    )["status"] == "revoked"


def test_revoke_is_idempotent_with_one_ledger_record(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    capability_id = _call(client, "submit_task", TASK)["capability_id"]

    first = _call(client, "revoke_capability", {
        "capability_id": capability_id, "reason": "first revocation",
    })
    assert first["status"] == "revoked"

    second = _call(client, "revoke_capability", {
        "capability_id": capability_id,
        "reason": "second revocation attempt",
        "revocation_class": "permanent",
    })
    assert second["status"] == "already_revoked"
    # No silent class escalation: the existing verdict is reported.
    assert second["revocation_class"] == "advisory"

    records = _revoke_records(tmp_path, capability_id)
    assert len(records) == 1, "a repeated revoke must not append a second record"
    assert records[0]["reason"] == "first revocation"


def test_revoke_unknown_capability_is_refused(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    result = _call(client, "revoke_capability", {
        "capability_id": "a" * 64, "reason": "cleanup",
    })
    assert result["status"] == "refused"
    assert "unknown capability" in result["note"].lower()


def test_revoke_requires_a_reason(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    capability_id = _call(client, "submit_task", TASK)["capability_id"]

    refused = _call(client, "revoke_capability", {
        "capability_id": capability_id,
    })
    assert refused["status"] == "refused"
    assert "reason" in refused["note"].lower()

    # Nothing was revoked: the capability is still authorized and executable.
    detail = _call(client, "get_capability", {"capability_id": capability_id})
    assert detail["status"] == "authorized"
    assert _revoke_records(tmp_path, capability_id) == []


def test_revoke_requires_admin_or_producer(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    capability_id = _call(client, "submit_task", TASK)["capability_id"]

    consumer = _call(client, "issue_token", {
        "principal": "consumer-1", "role": "consumer", "tenant": "t1",
    })["token"]
    refused = _call(client, "revoke_capability", {
        "capability_id": capability_id, "reason": "not allowed",
    }, token=consumer)
    assert refused["status"] == "refused"
    assert "admin or producer" in refused["note"].lower()

    detail = _call(client, "get_capability", {"capability_id": capability_id})
    assert detail["status"] == "authorized"


def test_producer_can_revoke(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    capability_id = _call(client, "submit_task", TASK)["capability_id"]

    producer = _call(client, "issue_token", {
        "principal": "producer-1", "role": "producer", "tenant": "t1",
    })["token"]
    result = _call(client, "revoke_capability", {
        "capability_id": capability_id, "reason": "superseded by producer",
    }, token=producer)
    assert result["status"] == "revoked"


def test_permanent_class_is_recorded_and_replayable(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    capability_id = _call(client, "submit_task", TASK)["capability_id"]

    result = _call(client, "revoke_capability", {
        "capability_id": capability_id,
        "reason": "unsafe output observed",
        "revocation_class": "permanent",
    })
    assert result["status"] == "revoked"
    assert result["revocation_class"] == "permanent"

    # The verdict is ledger-derived (D-010) and survives a fresh registry.
    assert _registry(tmp_path).revocation_class(capability_id) == "permanent"


def test_revoke_ledger_record_names_principal_reason_and_class(
    tmp_path, monkeypatch
):
    client = _client(tmp_path, monkeypatch)
    capability_id = _call(client, "submit_task", TASK)["capability_id"]

    _call(client, "revoke_capability", {
        "capability_id": capability_id,
        "reason": "acceptance criteria revised",
        "revocation_class": "advisory",
    })

    (record,) = _revoke_records(tmp_path, capability_id)
    assert record["from_status"] == "authorized"
    assert record["to_status"] == "revoked"
    assert record["event_type"] == "revoke"
    assert record["reason"] == "acceptance criteria revised"
    assert record["revocation_class"] == "advisory"
    assert record["authority"] == {
        "principal": "shared-token", "method": "human-approval",
    }


def test_revoke_rejects_unknown_revocation_class(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    capability_id = _call(client, "submit_task", TASK)["capability_id"]

    refused = _call(client, "revoke_capability", {
        "capability_id": capability_id,
        "reason": "typo class",
        "revocation_class": "punitive",
    })
    assert refused["status"] == "refused"
    assert "revocation_class" in refused["note"].lower()
    assert _revoke_records(tmp_path, capability_id) == []
