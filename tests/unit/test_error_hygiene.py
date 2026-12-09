"""TDD — error hygiene on tool failures (audit A6).

tools/call caught handler exceptions and returned
``{"error": "<ExceptionType>: <message>"}`` to the caller — internal
detail (exception types, file paths, library messages) leaked straight
to untrusted clients. The standalone MCP server did the same.

The fix pinned here: the full detail is logged server-side (existing
module logger, with a short opaque reference id), and the caller gets a
generic "internal error (ref: …)" carrying only that reference — enough
to correlate with server logs, nothing to reconnoiter with.
"""

import json
import re

import pytest

pytestmark = pytest.mark.unit

GATEWAY_TOKEN = "hygiene-token"
MCP_TOKEN = "mcp-hygiene-token"


def _gateway_client(tmp_path):
    from fastapi.testclient import TestClient

    from verge.gateway import create_gateway

    return TestClient(create_gateway(
        verge_root=tmp_path / "registry", token=GATEWAY_TOKEN))


def _mcp_server_client(tmp_path):
    from fastapi.testclient import TestClient

    from verge.mcp_server import create_app

    return TestClient(create_app(
        registry_root=tmp_path, now="2026-10-21T00:00:00Z",
        token=MCP_TOKEN))


def _call(client, name, args, token):
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": name, "arguments": args}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 200, r.text
    envelope = r.json()
    assert envelope.get("error") is None, envelope.get("error")
    return json.loads(envelope["result"]["content"][0]["text"])


def _assert_generic(payload) -> str:
    """The payload must be a generic internal error with a reference id;
    returns the reference."""
    assert "error" in payload, payload
    text = json.dumps(payload)
    assert "KeyError" not in text, f"internal detail leaked: {text}"
    assert "ValueError" not in text
    match = re.search(r"internal error \(ref: ([0-9a-f]+)\)",
                      payload["error"])
    assert match, f"no internal-error reference in: {text!r}"
    return match.group(1)


def test_gateway_tool_error_does_not_leak_internals(tmp_path):
    """A handler exception (submit_task without task_type raises
    KeyError inside the handler) must produce a generic error — never
    "KeyError: 'task_type'"."""
    client = _gateway_client(tmp_path)
    payload = _call(client, "submit_task", {}, GATEWAY_TOKEN)
    _assert_generic(payload)


def test_gateway_tool_error_is_logged_server_side(tmp_path, caplog):
    """The full detail lands in server logs with the same reference the
    client saw — operators can correlate, callers cannot reconnoiter."""
    import logging

    client = _gateway_client(tmp_path)
    with caplog.at_level(logging.ERROR, logger="verge.gateway"):
        payload = _call(client, "submit_task", {"input": {"x": 1}},
                        GATEWAY_TOKEN)
    ref = _assert_generic(payload)

    assert "KeyError" in caplog.text, (
        "the exception detail must be logged server-side"
    )
    assert ref in caplog.text, (
        "the client-visible reference must appear in the server log"
    )


def test_rest_submit_error_is_generic(tmp_path):
    """The REST submit surface keeps the same hygiene: an internal
    failure returns a generic 500 JSON error, not a traceback or
    exception-wrapped 500."""
    client = _gateway_client(tmp_path)
    r = client.post("/api/v1/tasks",
                    json={"input": {"emails": ["a@b.c"]}},
                    headers={"Authorization": f"Bearer {GATEWAY_TOKEN}"})
    assert r.status_code == 500, r.text
    body = r.json()
    assert "KeyError" not in r.text, r.text
    assert re.search(r"internal error \(ref: [0-9a-f]+\)", body["error"]), (
        body
    )


def test_mcp_server_tool_error_does_not_leak_internals(tmp_path):
    """Same hygiene on the standalone MCP server (verge_get_capability
    without capability_id raises KeyError inside the handler)."""
    client = _mcp_server_client(tmp_path)
    payload = _call(client, "verge_get_capability", {}, MCP_TOKEN)
    _assert_generic(payload)
