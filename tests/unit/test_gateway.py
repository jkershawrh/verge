"""TDD — the unified MCP gateway (Phase 1).

Red-first: the gateway is the single agent-facing endpoint for the entire
platform. VERGE tools are live; other components degrade gracefully to
stubs until their MCP wrappers are built.
"""

import functools
import json
import socket

import pytest

pytestmark = pytest.mark.unit

NOW = "2026-10-21T00:00:00Z"
TOKEN = "gw-test-token"


def _client(tmp_path, token=None):
    from verge.gateway import create_gateway
    from fastapi.testclient import TestClient

    app = create_gateway(verge_root=tmp_path, token=token)
    return TestClient(app)


def _rpc(client, method, params=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        body["params"] = params
    r = client.post("/mcp", json=body)
    assert r.status_code == 200
    return r.json()


def _call(client, name, args):
    result = _rpc(client, "tools/call", {"name": name, "arguments": args})
    return json.loads(result["result"]["content"][0]["text"])


def _unused_port() -> int:
    """A localhost port nothing is listening on (bound, then released)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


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


def test_tools_list_returns_full_catalog(tmp_path):
    client = _client(tmp_path)
    result = _rpc(client, "tools/list")
    tools = {t["name"] for t in result["result"]["tools"]}
    expected = {
        "submit_task", "list_capabilities", "get_capability", "verge_stats",
        "qualify_model", "select_model", "classify_signal", "recall_similar",
        "should_invoke_llm", "check_authority", "validate_action",
        "verify_receipt", "chain_status", "system_status",
    }
    assert expected <= tools


def test_submit_task_creates_and_reuses(tmp_path):
    client = _client(tmp_path)
    first = _call(client, "submit_task", TASK)
    assert first["status"] == "ok"
    assert first["created_capability"] is True
    second = _call(client, "submit_task", TASK)
    assert second["lane"] == "registry"
    assert second["llm_calls"] == 0


def test_system_status_reports_component_health(tmp_path):
    client = _client(tmp_path)
    status = _call(client, "system_status", {})
    assert status["gateway"] == "ok"
    assert status["verge"] == "ok"
    # These are stubs or unreachable — the gateway degrades gracefully
    assert "cascade" in status
    assert "eval_cards" in status


def test_gateway_requires_token_when_configured(tmp_path):
    client = _client(tmp_path, token=TOKEN)
    assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1,
                                     "method": "tools/list"}).status_code == 401
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                    headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200


def test_health_endpoint_open_for_probes(tmp_path):
    client = _client(tmp_path, token=TOKEN)
    assert client.get("/health").status_code == 200


def test_stub_tools_degrade_gracefully(tmp_path, monkeypatch):
    """When components are unreachable, tools degrade honestly — never fake results.

    Hermetic on purpose: the components' default ports are shared with real
    local deployments (8090 cascade, 8091 EAK, 8080 guardian, 18080 ARE), so
    a stray `oc port-forward` or dev server on any of them silently turns
    "not running" into "reached something unexpected" and the test fails for
    a reason that has nothing to do with the code. Point every integration at
    a port nothing listens on instead of trusting the machine's port state.
    """
    import verge.integrations as integrations

    closed = _unused_port()
    unreachable = f"http://127.0.0.1:{closed}"
    monkeypatch.setenv("VERGE_CASCADE_URL", unreachable)
    monkeypatch.setattr(
        integrations, "EakClient",
        functools.partial(integrations.EakClient, url=unreachable))
    monkeypatch.setattr(
        integrations, "GuardianClient",
        functools.partial(integrations.GuardianClient, url=unreachable))
    monkeypatch.setattr(
        integrations, "AreLedgerClient",
        functools.partial(integrations.AreLedgerClient, rest_url=unreachable))

    client = _client(tmp_path)
    # Cascade not running → classify_signal returns unavailable, not error
    result = _call(client, "classify_signal", {"signal": {"signal_type": "test"}})
    assert result["status"] == "unavailable"
    # EAK not running → check_authority returns DENIED (fail-closed, not fake-authorized)
    result = _call(client, "check_authority", {"agent_id": "a", "action": "b"})
    assert result["status"] == "unavailable"
    assert result["authorized"] is False  # fail-closed when EAK is unreachable
    # ARE not running → verify_receipt returns unavailable
    result = _call(client, "verify_receipt", {"receipt": {}})
    assert result["status"] in ("unavailable", "error")
    # Guardian not running → validate_action falls back to sandbox-only
    result = _call(client, "validate_action", {"action": {}})
    assert result.get("safe") is True  # sandbox still enforced
    assert result.get("validated") is False  # Guardian not reached


def test_list_and_get_capabilities(tmp_path):
    client = _client(tmp_path)
    created = _call(client, "submit_task", TASK)
    listing = _call(client, "list_capabilities", {})
    assert any(c["capability_id"] == created["capability_id"]
               for c in listing["capabilities"])
    detail = _call(client, "get_capability",
                   {"capability_id": created["capability_id"]})
    assert detail["status"] == "authorized"
