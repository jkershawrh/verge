"""TDD — REST API surface for non-MCP consumers (Phase 5).

Some consumers (dashboards, CLI tools, monitoring systems) prefer REST
over MCP JSON-RPC. This module adds REST endpoints that mirror the MCP
tools, sharing the same handlers and state.

Security (audit A1): every ``/api/v1/*`` route passes the same authn
gate as ``/mcp`` — a configured token is required (missing/wrong → 401),
and the mutating route (POST /api/v1/tasks) goes through the same rate
limiter and access logging as its MCP equivalent, keyed by the
authenticated principal and a route label (``rest:submit_task``).
"""

import json

import pytest

pytestmark = pytest.mark.unit

TOKEN = "rest-test-token"


def _client(tmp_path, **kwargs):
    from verge.gateway import create_gateway
    from fastapi.testclient import TestClient

    # verg_root is a subdirectory so sibling paths (access log, token
    # store) land inside tmp_path and stay per-test inspectable.
    app = create_gateway(verge_root=tmp_path / "registry", token=TOKEN,
                         **kwargs)
    return TestClient(app)


def _auth(token: str = TOKEN) -> dict:
    return {"Authorization": f"Bearer {token}"}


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
    response = client.post("/api/v1/tasks", json=TASK, headers=_auth())
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["output"]["normalized"] == ["alice@example.com"]


def test_rest_list_capabilities(tmp_path):
    client = _client(tmp_path)
    client.post("/api/v1/tasks", json=TASK, headers=_auth())
    response = client.get("/api/v1/capabilities", headers=_auth())
    assert response.status_code == 200
    data = response.json()
    assert len(data["capabilities"]) >= 1


def test_rest_tenant_analytics(tmp_path):
    client = _client(tmp_path)
    client.post("/api/v1/tasks", json={**TASK, "tenant": "acme"},
                headers=_auth())
    response = client.get("/api/v1/tenants/acme/analytics", headers=_auth())
    assert response.status_code == 200
    data = response.json()
    assert data["total_executions"] == 1


def test_rest_system_status(tmp_path):
    client = _client(tmp_path)
    response = client.get("/api/v1/status", headers=_auth())
    assert response.status_code == 200
    data = response.json()
    assert data["gateway"] == "ok"


def test_rest_submit_with_tenant_header(tmp_path):
    client = _client(tmp_path)
    response = client.post("/api/v1/tasks", json=TASK,
                           headers={**_auth(), "X-Tenant": "acme"})
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


# ─── A1: the REST surface must sit behind the same authn gate ──────────


def test_rest_submit_requires_authentication(tmp_path):
    """No token configured on the server must not mean an open REST API:
    with a token configured, a bare POST /api/v1/tasks is refused."""
    client = _client(tmp_path)
    response = client.post("/api/v1/tasks", json=TASK)
    assert response.status_code == 401, response.text
    assert "error" in response.json()


def test_rest_submit_rejects_wrong_token(tmp_path):
    client = _client(tmp_path)
    response = client.post("/api/v1/tasks", json=TASK, headers=_auth("wrong"))
    assert response.status_code == 401, response.text
    assert "error" in response.json()


def test_rest_submit_accepts_valid_token(tmp_path):
    client = _client(tmp_path)
    response = client.post("/api/v1/tasks", json=TASK, headers=_auth())
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


@pytest.mark.parametrize("path", [
    "/api/v1/capabilities",
    "/api/v1/capabilities/0000000000000000000000000000000000000000000000000000000000000000",
    "/api/v1/tenants/acme/analytics",
    "/api/v1/status",
    "/api/v1/domains",
])
def test_rest_read_routes_require_authentication(tmp_path, path):
    """Every /api/v1/* route — not just the mutating one — fails closed
    without a valid bearer token, and admits a valid one."""
    client = _client(tmp_path)
    bare = client.get(path)
    assert bare.status_code == 401, f"{path} was reachable without a token"
    assert "error" in bare.json()

    allowed = client.get(path, headers=_auth())
    assert allowed.status_code == 200, allowed.text


def test_rest_rate_limit_applies_to_submit(tmp_path):
    """Mutating REST calls share the gateway's rate limiter: exhausted
    budgets get a 429 carrying retry_after_seconds, like /mcp."""
    client = _client(tmp_path, rate_limit_max_calls=2,
                     rate_limit_window_seconds=60)
    for _ in range(2):
        response = client.post("/api/v1/tasks", json=TASK, headers=_auth())
        assert response.status_code == 200, response.text
    blocked = client.post("/api/v1/tasks", json=TASK, headers=_auth())
    assert blocked.status_code == 429, blocked.text
    body = blocked.json()
    assert "error" in body
    assert 0 < body["retry_after_seconds"] <= 60


def test_rest_submit_is_access_logged(tmp_path):
    """Mutating REST calls are access-logged with the authenticated
    principal and a route label, like their MCP equivalents."""
    client = _client(tmp_path)
    assert client.post("/api/v1/tasks", json=TASK,
                       headers=_auth()).status_code == 200

    log_path = tmp_path / "access.log"
    assert log_path.exists(), "REST submit must write to the access log"
    entries = [json.loads(line) for line in log_path.read_text().splitlines()
               if line.strip()]
    rest_entries = [e for e in entries if e["tool"] == "rest:submit_task"]
    assert rest_entries, f"no rest:submit_task entry in {entries}"
    assert rest_entries[-1]["principal"] == "shared-token"
    assert rest_entries[-1]["status"] == "ok"
