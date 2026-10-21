"""TDD — MCP authn gate (pre-pilot hardening, R-16 partial).

Red-first: without a token configured the server stays open (dev mode);
with VERGE_MCP_TOKEN / create_app(token=...) set, /mcp fails CLOSED
(401) for missing/wrong tokens and admits the bearer; /health stays open
for probes.
"""

import pytest

pytestmark = pytest.mark.unit

NOW = "2026-10-21T00:00:00Z"
TOKEN = "test-token-abc123"


def _client(tmp_path, token=None):
    from verge.mcp_server import create_app
    from fastapi.testclient import TestClient

    app = create_app(registry_root=tmp_path, now=NOW, token=token)
    return TestClient(app)


def _rpc_body():
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


def test_mcp_requires_token_when_configured(tmp_path):
    client = _client(tmp_path, token=TOKEN)
    assert client.post("/mcp", json=_rpc_body()).status_code == 401


def test_mcp_rejects_wrong_token(tmp_path):
    client = _client(tmp_path, token=TOKEN)
    response = client.post("/mcp", json=_rpc_body(),
                           headers={"Authorization": "Bearer wrong"})
    assert response.status_code == 401


def test_mcp_admits_bearer_token(tmp_path):
    client = _client(tmp_path, token=TOKEN)
    response = client.post("/mcp", json=_rpc_body(),
                           headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 200
    assert "tools" in response.json()["result"]


def test_health_stays_open_for_probes(tmp_path):
    client = _client(tmp_path, token=TOKEN)
    assert client.get("/health").status_code == 200


def test_malformed_authorization_header_fails_closed(tmp_path):
    client = _client(tmp_path, token=TOKEN)
    response = client.post("/mcp", json=_rpc_body(),
                           headers={"Authorization": TOKEN})
    assert response.status_code == 401
