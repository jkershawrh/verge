"""TDD — request-body size cap (audit A2).

Nothing bounded the request body before ``await request.json()``: a
client could stream an arbitrarily large body into the gateway (or the
standalone MCP server) and have it fully buffered and parsed. The fix
is a hard cap — Content-Length above the cap is rejected before any
read, chunked bodies are read incrementally and aborted the moment the
cap is exceeded (the whole body is never held in memory).

- default cap 1 MiB, overridable via ``VERGE_MAX_BODY_BYTES``
- invalid env values fall back to the default (fail-closed: the cap is
  never disabled by a typo)
- applied at gateway /mcp, gateway REST submit, and mcp_server /mcp,
- 413 with a JSON-RPC-shaped error (-32002) on the JSON-RPC routes,
  a plain error object on REST.
"""

import asyncio
import json

import pytest

pytestmark = pytest.mark.unit

TOKEN = "cap-test-token"
MIB = 1024 * 1024


def _gateway_client(tmp_path, **kwargs):
    from fastapi.testclient import TestClient

    from verge.gateway import create_gateway

    return TestClient(create_gateway(
        verge_root=tmp_path / "registry", token=TOKEN, **kwargs))


def _mcp_server_client(tmp_path):
    from fastapi.testclient import TestClient

    from verge.mcp_server import create_app

    return TestClient(create_app(
        registry_root=tmp_path, now="2026-10-21T00:00:00Z", token=TOKEN))


def _padded_body(padding: int) -> dict:
    """A valid tools/list request bloated past ``padding`` bytes."""
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/list",
            "pad": "x" * padding}


def test_mcp_rejects_oversized_content_length(tmp_path):
    """A Content-Length over the cap is rejected with 413 before any
    tool runs — the body is never parsed."""
    client = _gateway_client(tmp_path)
    r = client.post("/mcp", json=_padded_body(2 * MIB),
                    headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 413, r.text
    error = r.json()["error"]
    assert error["code"] == -32002
    assert "too large" in error["message"]


def test_mcp_rejects_oversized_chunked_body_without_buffering(tmp_path):
    """A chunked body over the cap is rejected the moment the cap is
    exceeded — the generator is not drained to the end."""
    import httpx

    from verge.gateway import create_gateway

    app = create_gateway(verge_root=tmp_path / "registry", token=TOKEN)
    consumed = {"chunks": 0}
    chunk = b"x" * (64 * 1024)
    total_chunks = 48  # 3 MiB total, cap is 1 MiB

    async def body_stream():
        for _ in range(total_chunks):
            consumed["chunks"] += 1
            yield chunk

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test",
        ) as client:
            return await client.post(
                "/mcp", content=body_stream(),
                headers={"Authorization": f"Bearer {TOKEN}",
                         "Content-Type": "application/json"},
            )

    response = asyncio.run(scenario())
    assert response.status_code == 413, response.text
    error = response.json()["error"]
    assert error["code"] == -32002
    # The read aborted at the cap: far fewer than the full 48 chunks
    # (a 1 MiB cap is 16 chunks; allow transport slack, not draining).
    assert consumed["chunks"] <= 16 + 4, (
        f"read {consumed['chunks']} chunks — the cap must abort the read"
    )


def test_mcp_accepts_body_under_the_cap(tmp_path):
    """Ordinary requests are unaffected by the cap."""
    client = _gateway_client(tmp_path)
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1,
                                  "method": "tools/list"},
                    headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    assert "tools" in r.json()["result"]


def test_rest_submit_rejects_oversized_body(tmp_path):
    """The REST submit route applies the same cap (REST error style)."""
    client = _gateway_client(tmp_path)
    task = {"task_type": "data.string.normalize_email_list",
            "input": {"emails": ["a@b.c"]},
            "input_schema": {"type": "object"},
            "output_schema": {"type": "object"},
            "example_input": {"emails": ["x@y.z"]},
            "example_expected": {"normalized": ["x@y.z"]},
            "pad": "x" * (2 * MIB)}
    r = client.post("/api/v1/tasks", json=task,
                    headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 413, r.text
    assert "error" in r.json()


def test_mcp_server_rejects_oversized_body(tmp_path):
    """The standalone MCP server applies the same cap."""
    client = _mcp_server_client(tmp_path)
    r = client.post("/mcp", json=_padded_body(2 * MIB),
                    headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 413, r.text
    error = r.json()["error"]
    assert error["code"] == -32002
    assert "too large" in error["message"]


def test_body_cap_is_env_configurable(tmp_path, monkeypatch):
    """VERGE_MAX_BODY_BYTES tightens the cap; under-cap bodies pass."""
    monkeypatch.setenv("VERGE_MAX_BODY_BYTES", "4096")
    client = _gateway_client(tmp_path)
    headers = {"Authorization": f"Bearer {TOKEN}"}

    ok = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1,
                                   "method": "tools/list",
                                   "pad": "x" * 1024},
                     headers=headers)
    assert ok.status_code == 200

    rejected = client.post("/mcp", json=_padded_body(8192),
                           headers=headers)
    assert rejected.status_code == 413, rejected.text


def test_body_cap_invalid_env_falls_back_to_default(tmp_path, monkeypatch):
    """A malformed env value must disable nothing: the default 1 MiB cap
    still applies (fail-closed)."""
    monkeypatch.setenv("VERGE_MAX_BODY_BYTES", "not-a-number")
    client = _gateway_client(tmp_path)
    r = client.post("/mcp", json=_padded_body(2 * MIB),
                    headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 413, r.text
