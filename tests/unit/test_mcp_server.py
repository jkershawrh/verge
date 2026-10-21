"""TDD — the VERGE MCP server surface.

Red-first: written before verge.mcp_server existed. Hermetic (simulated
backend). The protocol shape matches the ecosystem's multi-agent-quickstart
MCP contract: JSON-RPC 2.0 over POST /mcp with tools/list and tools/call.
"""

import json

import pytest

pytestmark = pytest.mark.unit

NOW = "2026-10-21T00:00:00Z"


def _client(tmp_path):
    from verge.mcp_server import create_app

    app = create_app(registry_root=tmp_path, now=NOW)
    from fastapi.testclient import TestClient

    return TestClient(app)


def _rpc(client, method, params=None, id_=1):
    body = {"jsonrpc": "2.0", "id": id_, "method": method}
    if params is not None:
        body["params"] = params
    response = client.post("/mcp", json=body)
    assert response.status_code == 200
    return response.json()


def _call_tool(client, name, arguments):
    result = _rpc(client, "tools/call", {"name": name, "arguments": arguments})
    assert "result" in result, result
    text = result["result"]["content"][0]["text"]
    return json.loads(text)


TASK_ARGS = {
    "task_type": "data.string.normalize_email_list",
    "input": {"emails": ["  Alice@Example.COM "]},
    "input_schema": {
        "type": "object", "required": ["emails"],
        "properties": {"emails": {"type": "array",
                                  "items": {"type": "string"}}},
    },
    "output_schema": {
        "type": "object", "required": ["normalized"],
        "properties": {"normalized": {"type": "array",
                                      "items": {"type": "string"}}},
    },
    "example_input": {"emails": [" Bob@Example.COM "]},
    "example_expected": {"normalized": ["bob@example.com"]},
}


def test_tools_list_returns_verge_tools(tmp_path):
    client = _client(tmp_path)
    result = _rpc(client, "tools/list")
    tools = {t["name"]: t for t in result["result"]["tools"]}
    assert "verge_submit_task" in tools
    assert "verge_list_capabilities" in tools
    assert "verge_get_capability" in tools
    assert "verge_stats" in tools
    # Every tool carries an inputSchema.
    assert all("inputSchema" in t for t in tools.values())


def test_submit_creates_capability_and_reuses_on_second_call(tmp_path):
    client = _client(tmp_path)
    first = _call_tool(client, "verge_submit_task", TASK_ARGS)
    assert first["status"] == "ok", first
    assert first["output"] == {"normalized": ["alice@example.com"]}
    assert first["created_capability"] is True
    assert first["llm_calls"] == 1

    second = _call_tool(client, "verge_submit_task", TASK_ARGS)
    assert second["status"] == "ok"
    assert second["lane"] == "registry"
    assert second["llm_calls"] == 0
    assert second["capability_id"] == first["capability_id"]


def test_list_and_get_capabilities(tmp_path):
    client = _client(tmp_path)
    created = _call_tool(client, "verge_submit_task", TASK_ARGS)
    listing = _call_tool(client, "verge_list_capabilities", {})
    assert any(c["capability_id"] == created["capability_id"]
               for c in listing["capabilities"])
    detail = _call_tool(client, "verge_get_capability",
                        {"capability_id": created["capability_id"]})
    assert detail["task_type"] == TASK_ARGS["task_type"]
    assert detail["status"] == "authorized"
    assert {"static", "property"} <= {v["kind"]
                                      for v in detail["verification"]}


def test_stats_report_registry_and_cost(tmp_path):
    client = _client(tmp_path)
    _call_tool(client, "verge_submit_task", TASK_ARGS)
    stats = _call_tool(client, "verge_stats", {})
    assert stats["capabilities"] >= 1
    assert stats["families"] >= 1
    assert stats["cost"]["events"] >= 5


def test_invalid_task_is_rejected_not_crashed(tmp_path):
    client = _client(tmp_path)
    result = _call_tool(client, "verge_submit_task",
                        {"task_type": "x.y", "input": "not-an-object"})
    assert result["status"] == "rejected"


def test_unknown_tool_returns_jsonrpc_error(tmp_path):
    client = _client(tmp_path)
    result = _rpc(client, "tools/call", {"name": "nope", "arguments": {}})
    assert "error" in result
