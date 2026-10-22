"""TDD — REST API surface for non-MCP consumers (Phase 5).

Some consumers (dashboards, CLI tools, monitoring systems) prefer REST
over MCP JSON-RPC. This module adds REST endpoints that mirror the MCP
tools, sharing the same handlers and state.
"""

import json

import pytest

pytestmark = pytest.mark.unit


def _client(tmp_path):
    from verge.gateway import create_gateway
    from fastapi.testclient import TestClient

    app = create_gateway(verge_root=tmp_path)
    return TestClient(app)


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


def test_rest_submit_task(tmp_path):
    client = _client(tmp_path)
    response = client.post("/api/v1/tasks", json=TASK)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["output"]["normalized"] == ["alice@example.com"]


def test_rest_list_capabilities(tmp_path):
    client = _client(tmp_path)
    client.post("/api/v1/tasks", json=TASK)
    response = client.get("/api/v1/capabilities")
    assert response.status_code == 200
    data = response.json()
    assert len(data["capabilities"]) >= 1


def test_rest_tenant_analytics(tmp_path):
    client = _client(tmp_path)
    client.post("/api/v1/tasks", json={**TASK, "tenant": "acme"})
    response = client.get("/api/v1/tenants/acme/analytics")
    assert response.status_code == 200
    data = response.json()
    assert data["total_executions"] == 1


def test_rest_system_status(tmp_path):
    client = _client(tmp_path)
    response = client.get("/api/v1/status")
    assert response.status_code == 200
    data = response.json()
    assert data["gateway"] == "ok"


def test_rest_submit_with_tenant_header(tmp_path):
    client = _client(tmp_path)
    response = client.post("/api/v1/tasks", json=TASK,
                           headers={"X-Tenant": "acme"})
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
