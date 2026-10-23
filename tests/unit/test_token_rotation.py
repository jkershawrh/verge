"""TDD — self-service token rotation over MCP.

The pilot onboarding story ("token provided by the platform team") has a
rotation gap: a consumer team cannot replace a compromised or aged token
without a platform-team round trip. The TokenStore already issues, verifies
and revokes principal tokens — the missing piece is the MCP surface.

Rules pinned here:
- ``rotate_token``: any TokenStore-issued principal, authenticated with
  their current token, receives a replacement (same principal/role/tenant);
  the old token is revoked atomically; the new token is shown exactly once.
- The shared admin token is NOT rotatable over MCP (it lives in the
  cluster secret; rotating it is a platform-team operation).
- ``issue_token``: admin-only — onboards a new principal with a chosen
  role and tenant. Non-admins are refused.
"""

import json

import pytest

pytestmark = pytest.mark.unit


def _client(tmp_path, monkeypatch, *, token="secret-token"):
    from fastapi.testclient import TestClient

    from verge.gateway import create_gateway

    monkeypatch.delenv("VERGE_REQUIRE_EVALUATION_CARDS", raising=False)
    app = create_gateway(token=token, verge_root=tmp_path / "registry")
    return TestClient(app)


def _call(client, name, arguments, token="secret-token"):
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


def test_rotate_token_replaces_own_token(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)

    # onboard a consumer via the admin tool
    issued = _call(client, "issue_token", {
        "principal": "dev-sandbox", "role": "consumer",
        "tenant": "dev-sandbox",
    })
    their_token = issued["token"]

    # the new token authenticates and can act
    first = _call(client, "system_status", {}, token=their_token)
    assert first["gateway"] == "ok"

    # rotate: authenticated with the current token
    rotated = _call(client, "rotate_token", {}, token=their_token)
    assert rotated["principal"] == "dev-sandbox"
    assert rotated["role"] == "consumer"
    new_token = rotated["token"]
    assert new_token and new_token != their_token

    # the new token works; the old one is rejected at the auth gate
    ok = _call(client, "system_status", {}, token=new_token)
    assert ok["gateway"] == "ok"
    old_response = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": "system_status", "arguments": {}}},
        headers={"Authorization": f"Bearer {their_token}"},
    )
    assert old_response.status_code == 401, (
        "revoked token must be rejected at the auth gate"
    )


def test_shared_admin_token_is_not_rotatable_over_mcp(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    result = _call(client, "rotate_token", {}, token="secret-token")
    assert result.get("status") == "refused"
    assert "platform team" in result.get("note", "").lower()


def test_issue_token_is_admin_only(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    issued = _call(client, "issue_token", {
        "principal": "consumer-1", "role": "consumer", "tenant": "t1",
    })
    consumer_token = issued["token"]

    refused = _call(client, "issue_token", {
        "principal": "sneaky", "role": "admin", "tenant": "t1",
    }, token=consumer_token)
    assert refused.get("status") == "refused"
    assert "admin" in refused.get("note", "").lower()
