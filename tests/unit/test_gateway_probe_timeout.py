"""TDD — the gateway availability probe must not call a slow service dead.

Production evidence, 2026-11-30: six consecutive gateway ``/health`` calls
read ok, unreachable, unreachable, ok, ok, ok while direct requests to
cascade ``/health`` answered 200 in 0.13-1.25 s. The probe's hard-coded 2 s
client cap was turning a slow-but-healthy service into a red
``cascade: unreachable``, so a single-replica Service looked down whenever
it was busy.

These tests pin the two halves of the fix:

- a cascade that answers after the old 2 s cap is still reported ``ok``;
- the cap is tunable per deployment via ``VERGE_PROBE_TIMEOUT_SECONDS``, and
  a bad value falls back to the default rather than crashing the probe.
"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytestmark = pytest.mark.unit

# Answers 200, but only after longer than the old 2 s hard-coded timeout.
SLOW_SECONDS = 2.5


def _client(tmp_path):
    from verge.gateway import create_gateway
    from fastapi.testclient import TestClient

    app = create_gateway(verge_root=tmp_path)
    return TestClient(app)


def _system_status(client):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "system_status", "arguments": {}}}
    r = client.post("/mcp", json=body)
    assert r.status_code == 200
    return json.loads(r.json()["result"]["content"][0]["text"])


class _SlowHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 (http.server API)
        if self.path == "/health":
            time.sleep(SLOW_SECONDS)
            self._ok(b"ok")
        elif self.path == "/healthz":
            self._ok(json.dumps({"ready": True}).encode())
        else:
            self.send_error(404)

    def _ok(self, body):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def slow_service():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _SlowHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_slow_cascade_is_not_reported_unreachable(tmp_path, slow_service,
                                                  monkeypatch):
    """The 2 s cap said unreachable; a 2.5 s healthy answer must read ok."""
    monkeypatch.setenv("VERGE_CASCADE_URL", slow_service)
    monkeypatch.delenv("VERGE_PROBE_TIMEOUT_SECONDS", raising=False)

    status = _system_status(_client(tmp_path))

    assert status["cascade"] == "ok"


def test_probe_timeout_is_configurable(tmp_path, slow_service, monkeypatch):
    """A cap below the service's latency reports unreachable — on purpose."""
    monkeypatch.setenv("VERGE_CASCADE_URL", slow_service)
    monkeypatch.setenv("VERGE_PROBE_TIMEOUT_SECONDS", "0.5")

    status = _system_status(_client(tmp_path))

    assert status["cascade"] == "unreachable"


def test_invalid_probe_timeout_falls_back_to_default(tmp_path, slow_service,
                                                     monkeypatch):
    """A malformed env value must not disable or crash the probe."""
    monkeypatch.setenv("VERGE_CASCADE_URL", slow_service)
    monkeypatch.setenv("VERGE_PROBE_TIMEOUT_SECONDS", "not-a-number")

    status = _system_status(_client(tmp_path))

    assert status["cascade"] == "ok"
