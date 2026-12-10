"""TDD — gateway proxy truth: service-backed tools must really call services.

Red-first. A tool that answers ``{"status": "available", "note": "proxy to
X"}`` without contacting X is a lie with a familiar shape: the agent believes
a capability exists and acts on the belief. As verified in production, a
duplicate ``def _recall_similar`` shadowed the real implementation (later def
wins), and ``classify_signal`` / ``qualify_model`` / ``should_invoke_llm``
returned "available" notes without performing any call.

These tests pin the honest contract:

- ``recall_similar`` / ``classify_signal`` / ``should_invoke_llm`` perform
  real HTTP calls to the configured Cascade service and return its actual
  data — or an honest "unavailable" when it cannot be reached. Never a bare
  "available" note.
- ``qualify_model`` never fabricates qualification: eval-cards exposes no
  qualification-lookup endpoint (its MCP surface validates/notarizes
  evaluation cards), so the tool reports "not_implemented".
- Service base URLs are read from ``VERGE_CASCADE_URL`` /
  ``VERGE_EVALCARDS_URL`` (localhost defaults), so a k8s deployment can
  point the gateway at real services.
- ``tools/list`` never advertises a tool the gateway cannot dispatch, and
  the advertised count matches TOOL_CATALOG (27 — authorize_capability
  joined the catalog with the R-20 authorization-hold work).
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

pytestmark = pytest.mark.unit

# A port nothing binds in userland: connection refused, immediately.
UNREACHABLE_URL = "http://127.0.0.1:1"

CASCADE_MEMORY = [
    {
        "signal_type": "event_unhealthy",
        "severity": "medium",
        "content": {"pod": "api-7f8b9", "namespace": "prod"},
        "outcome": {"classification": "needs_attention", "confidence": 0.9},
    },
    {
        "signal_type": "event_unhealthy",
        "severity": "low",
        "content": {"pod": "sidecar-1a", "namespace": "dev"},
        "outcome": {"classification": "routine_noise", "confidence": 0.95},
    },
]

CASCADE_CLASSIFY_RESPONSE = {
    "total": 1,
    "compressed": 0,
    "survivors": 1,
    "compression_ratio": 0.0,
    "cascade_ms": 2.1,
    "signals_needing_attention": [
        {
            "signal_type": "event_unhealthy",
            "severity": "high",
            "content": {"pod": "api-7f8b9"},
            "triage": "needs_attention",
        }
    ],
    "triaged_repeats": 0,
    "triage_eligible": 1,
    "triage_unqualified": 0,
}

# Shape of the real cascade-compression GET /stats response
# (cascade_compression/service.py): compression stats plus an LLM summary
# whose activated_types lists signal types currently handled by activated
# deterministic agents (no LLM needed).
CASCADE_STATS_RESPONSE = {
    "stats": {"signals_processed": 1000, "suppressed": 950},
    "llm": {
        "classified": 1000,
        "noise": 950,
        "important": 50,
        "noise_pct": 95.0,
        "top_noise_types": [
            {"signal_type": "event_unhealthy", "noise_count": 500,
             "activated": True},
        ],
        "activated_types": ["event_unhealthy"],
    },
    "activated_agents": ["event_unhealthy"],
    "promotion_log": [],
}

# eval-cards mcp_server.py serves /healthz (not /health) with this body.
EVALCARDS_HEALTHZ = {"ready": True}


class StubService:
    """A tiny local HTTP service standing in for Cascade / eval-cards.

    ``routes`` maps ``(method, path)`` to ``(status, json_body)``. Every
    served request is recorded as ``(method, path, body)`` so tests can
    prove the gateway performed a real call and sent the real payload.
    """

    def __init__(self, routes: dict):
        self.routes = dict(routes)
        self.requests: list[tuple[str, str, str]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _respond(self):
                body_text = ""
                if self.command == "POST":
                    length = int(self.headers.get("Content-Length", 0))
                    body_text = self.rfile.read(length).decode("utf-8")
                outer.requests.append((self.command, self.path, body_text))
                status, body = outer.routes.get(
                    (self.command, self.path),
                    (404, {"error": f"no route for {self.command} {self.path}"}),
                )
                payload = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self):
                self._respond()

            def do_POST(self):
                self._respond()

            def log_message(self, *args):  # keep test output quiet
                pass

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        self._thread = threading.Thread(
            target=self._server.serve_forever, daemon=True
        )
        self._thread.start()

    def served(self, method: str, path: str) -> list[str]:
        """Bodies of the requests this stub received for (method, path)."""
        return [b for m, p, b in self.requests if (m, p) == (method, path)]

    def stop(self):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


@pytest.fixture
def stub_factory():
    """Start stub services; stop them all when the test ends."""
    made: list[StubService] = []

    def _make(routes: dict) -> StubService:
        stub = StubService(routes)
        made.append(stub)
        return stub

    yield _make
    for stub in made:
        stub.stop()


def _client(tmp_path):
    from fastapi.testclient import TestClient
    from verge.gateway import create_gateway

    return TestClient(create_gateway(verge_root=tmp_path))


def _call(client, name, args):
    body = {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": name, "arguments": args},
    }
    r = client.post("/mcp", json=body)
    assert r.status_code == 200, r.text
    result = r.json()
    assert "error" not in result, result
    return json.loads(result["result"]["content"][0]["text"])


def _cascade_stub(stub_factory):
    """A stub speaking the Cascade service surface the gateway must call."""
    return stub_factory({
        ("GET", "/health"): (200, {"status": "ok"}),
        ("POST", "/recall"): (200, {"matches": CASCADE_MEMORY, "query_ms": 1.2}),
        ("POST", "/cascade"): (200, CASCADE_CLASSIFY_RESPONSE),
        ("GET", "/stats"): (200, CASCADE_STATS_RESPONSE),
    })


# ── recall_similar: the real implementation must be live ──────────────


def test_recall_similar_returns_real_memories_from_reachable_cascade(
    tmp_path, monkeypatch, stub_factory
):
    stub = _cascade_stub(stub_factory)
    monkeypatch.setenv("VERGE_CASCADE_URL", stub.url)
    client = _client(tmp_path)

    result = _call(client, "recall_similar", {
        "signal": {"signal_type": "event_unhealthy", "severity": "medium"},
        "limit": 5,
    })

    # The memories come from the service, not from the gateway.
    assert result.get("memories") == CASCADE_MEMORY
    assert result.get("count") == 2
    # A reachable service must never yield a bare "available" note.
    assert result.get("status") != "available"
    # And the gateway must have actually POSTed to the service.
    recall_bodies = stub.served("POST", "/recall")
    assert recall_bodies, "recall_similar must call the Cascade service"
    sent = json.loads(recall_bodies[0])
    # Real Cascade contract: flat SignalInput body (no envelope, no
    # server-side limit — verified against cascade_compression.service).
    assert sent["signal_type"] == "event_unhealthy"
    assert "limit" not in sent


def test_recall_similar_unreachable_cascade_is_honest(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("VERGE_CASCADE_URL", UNREACHABLE_URL)
    client = _client(tmp_path)

    result = _call(client, "recall_similar", {
        "signal": {"signal_type": "event_unhealthy", "severity": "medium"},
    })

    assert result["status"] == "unavailable"
    assert "memories" not in result
    assert "count" not in result
    # The honest response identifies what could not be recalled.
    assert result.get("signal_type") == "event_unhealthy"


# ── classify_signal: a real call to Cascade's pipeline, or honesty ────


def test_classify_signal_performs_real_cascade_call(
    tmp_path, monkeypatch, stub_factory
):
    stub = _cascade_stub(stub_factory)
    monkeypatch.setenv("VERGE_CASCADE_URL", stub.url)
    client = _client(tmp_path)

    result = _call(client, "classify_signal", {
        "signal": {"signal_type": "event_unhealthy", "severity": "high"},
    })

    assert result.get("status") != "available"
    # A real POST /cascade happened, carrying the actual signal.
    cascade_bodies = stub.served("POST", "/cascade")
    assert cascade_bodies, "classify_signal must call the Cascade service"
    sent = json.loads(cascade_bodies[0])
    assert sent["signals"][0]["signal_type"] == "event_unhealthy"
    # The service's actual response data is returned, not a note.
    assert result["total"] == 1
    assert result["signals_needing_attention"][0]["triage"] == "needs_attention"


def test_classify_signal_unreachable_cascade_is_honest(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("VERGE_CASCADE_URL", UNREACHABLE_URL)
    client = _client(tmp_path)

    result = _call(client, "classify_signal", {
        "signal": {"signal_type": "event_unhealthy", "severity": "high"},
    })

    assert result["status"] == "unavailable"
    assert "signals_needing_attention" not in result
    assert result.get("signal_type") == "event_unhealthy"


# ── should_invoke_llm: decided from Cascade's real stats ──────────────


def test_should_invoke_llm_skips_for_activated_deterministic_agent(
    tmp_path, monkeypatch, stub_factory
):
    stub = _cascade_stub(stub_factory)
    monkeypatch.setenv("VERGE_CASCADE_URL", stub.url)
    client = _client(tmp_path)

    # event_unhealthy has an activated deterministic agent in /stats.
    result = _call(client, "should_invoke_llm", {
        "signal": {"signal_type": "event_unhealthy", "severity": "high"},
    })

    assert stub.served("GET", "/stats"), "must read Cascade's real stats"
    assert result["decision"] == "skip"
    assert result["basis"] == "cascade_activated_agents"
    assert result.get("status") != "available"


def test_should_invoke_llm_invokes_without_activated_agent(
    tmp_path, monkeypatch, stub_factory
):
    stub = _cascade_stub(stub_factory)
    monkeypatch.setenv("VERGE_CASCADE_URL", stub.url)
    client = _client(tmp_path)

    # No activated agent for this type in /stats → the signal needs a model.
    result = _call(client, "should_invoke_llm", {
        "signal": {"signal_type": "novel_failure", "severity": "high"},
    })

    assert stub.served("GET", "/stats"), "must read Cascade's real stats"
    assert result["decision"] == "invoke"
    assert result["basis"] == "cascade_activated_agents"


def test_should_invoke_llm_unreachable_cascade_fails_open_for_routing(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("VERGE_CASCADE_URL", UNREACHABLE_URL)
    client = _client(tmp_path)

    result = _call(client, "should_invoke_llm", {
        "signal": {"signal_type": "event_unhealthy", "severity": "high"},
    })

    assert result["status"] == "unavailable"
    assert result["decision"] == "invoke"


# ── qualify_model: honest not_implemented, never a fake proxy ─────────


def test_qualify_model_is_honest_not_implemented(tmp_path, monkeypatch):
    # Even with a reachable eval-cards service there is no
    # qualification-lookup endpoint to call: the tool must say so.
    client = _client(tmp_path)

    result = _call(client, "qualify_model", {
        "model": "glm-5.3", "task_class": "triage",
    })

    assert result["status"] == "not_implemented"
    assert result.get("model") == "glm-5.3"
    assert result.get("task_class") == "triage"
    assert result.get("status") != "available"


def test_qualify_model_never_claims_available_with_reachable_evalcards(
    tmp_path, monkeypatch, stub_factory
):
    stub = stub_factory({("GET", "/healthz"): (200, EVALCARDS_HEALTHZ)})
    monkeypatch.setenv("VERGE_EVALCARDS_URL", stub.url)
    client = _client(tmp_path)

    result = _call(client, "qualify_model", {
        "model": "glm-5.3", "task_class": "triage",
    })

    # Reachable service, but no real endpoint answers the question —
    # so never "available", never fabricated pass-all@k data.
    assert result.get("status") not in ("available",)
    assert "pass_all_k" not in result
    assert result["status"] == "not_implemented"


# ── env-configurable base URLs ────────────────────────────────────────


def test_system_status_uses_env_configured_service_urls(
    tmp_path, monkeypatch, stub_factory
):
    cascade = _cascade_stub(stub_factory)
    evalcards = stub_factory({("GET", "/healthz"): (200, EVALCARDS_HEALTHZ)})
    monkeypatch.setenv("VERGE_CASCADE_URL", cascade.url)
    monkeypatch.setenv("VERGE_EVALCARDS_URL", evalcards.url)
    client = _client(tmp_path)

    status = _call(client, "system_status", {})

    assert status["cascade"] == "ok"
    assert status["eval_cards"] == "ok"


def test_evalcards_health_distinguishes_evalcards_from_other_services(
    tmp_path, monkeypatch, stub_factory
):
    """Port 18080 also hosts the ARE ledger REST API in this ecosystem; its
    /healthz answers plain "ok". That must not be reported as eval-cards."""
    are_ledger_shaped = stub_factory({("GET", "/healthz"): (200, "ok")})
    monkeypatch.setenv("VERGE_EVALCARDS_URL", are_ledger_shaped.url)
    client = _client(tmp_path)

    status = _call(client, "system_status", {})

    assert status["eval_cards"] == "unreachable"


# ── catalog truth: every advertised tool is dispatchable, count is 27 ─


def test_tools_list_count_matches_catalog(tmp_path):
    from verge.gateway import TOOL_CATALOG

    client = _client(tmp_path)
    r = client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/list",
    })
    tools = r.json()["result"]["tools"]

    assert len(tools) == len(TOOL_CATALOG) == 27
    assert {t["name"] for t in tools} == {t["name"] for t in TOOL_CATALOG}


def test_every_catalogued_tool_is_dispatchable(tmp_path):
    """tools/list must not advertise tools the gateway cannot dispatch.

    explain_capability was in TOOL_CATALOG but missing from the handler
    table: calling it returned "unknown tool" while tools/list advertised
    it. A catalog entry without a handler is the same species of lie as
    an "available" note without a call.
    """
    client = _client(tmp_path)
    r = client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {
            "name": "explain_capability",
            "arguments": {"capability_id": "does-not-exist"},
        },
    })
    result = r.json()

    # Dispatched (handler ran and answered honestly), not "unknown tool".
    assert "error" not in result, result
    payload = json.loads(result["result"]["content"][0]["text"])
    assert "error" in payload  # honest: no such capability
