"""TDD — tenant analytics via the MCP gateway (Phase 5)."""

import json

import pytest

pytestmark = pytest.mark.unit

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


def _client(tmp_path):
    from verge.gateway import create_gateway
    from fastapi.testclient import TestClient

    app = create_gateway(verge_root=tmp_path)
    return TestClient(app)


def _call(client, name, args):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": args}}
    r = client.post("/mcp", json=body)
    return json.loads(r.json()["result"]["content"][0]["text"])


def test_submit_task_includes_duration_and_tenant(tmp_path):
    client = _client(tmp_path)
    result = _call(client, "submit_task", {**TASK, "tenant": "acme"})
    assert result["status"] == "ok"
    assert "duration_ms" in result
    assert result["duration_ms"] > 0


def test_tenant_analytics_after_submissions(tmp_path):
    client = _client(tmp_path)
    # Submit twice for tenant acme (first creates, second reuses)
    _call(client, "submit_task", {**TASK, "tenant": "acme"})
    _call(client, "submit_task", {**TASK, "tenant": "acme"})

    analytics = _call(client, "tenant_analytics", {"tenant": "acme"})
    assert analytics["total_executions"] == 2
    assert analytics["total_llm_calls"] == 1  # first call needed LLM
    assert analytics["cache_hit_rate"] == 0.5  # 1 of 2 was cached
    assert analytics["llm_calls_avoided"] == 1
    assert len(analytics["capabilities"]) >= 1


def test_tenant_analytics_empty_tenant(tmp_path):
    client = _client(tmp_path)
    analytics = _call(client, "tenant_analytics", {"tenant": "nobody"})
    assert analytics["total_executions"] == 0
    assert analytics["cache_hit_rate"] == 0.0


def test_tenant_isolation_in_analytics(tmp_path):
    client = _client(tmp_path)
    _call(client, "submit_task", {**TASK, "tenant": "acme"})
    _call(client, "submit_task", {**TASK, "tenant": "beta"})

    acme = _call(client, "tenant_analytics", {"tenant": "acme"})
    beta = _call(client, "tenant_analytics", {"tenant": "beta"})

    assert acme["total_executions"] == 1
    assert beta["total_executions"] == 1
    # Separate tenants tracked independently
    assert acme["capabilities"] != [] or beta["capabilities"] != []
