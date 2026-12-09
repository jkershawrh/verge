"""TDD — gateway hardening: rate limiting, /metrics, transparent explanations.

Red-first: the RateLimiter exists in verge.saas but the gateway never calls
it; there is no /metrics endpoint; submit_task explanations lack the
mandatory honesty sections (what_this_does_not_prove, assumptions). These
tests wire all three demands into the gateway's request flow.
"""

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


def _client(tmp_path, **kwargs):
    from verge.gateway import create_gateway
    from fastapi.testclient import TestClient

    app = create_gateway(verge_root=tmp_path, **kwargs)
    return TestClient(app)


def _rpc(client, method, params=None, headers=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        body["params"] = params
    r = client.post("/mcp", json=body, headers=headers or {})
    assert r.status_code == 200
    return r.json()


def _call(client, name, args, headers=None):
    result = _rpc(client, "tools/call", {"name": name, "arguments": args},
                  headers=headers)
    assert "error" not in result, result.get("error")
    return json.loads(result["result"]["content"][0]["text"])


def _plain_metrics(text):
    """Map of unlabeled metric name -> float value."""
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "{" in line:
            continue
        name, _, value = line.rpartition(" ")
        values[name] = float(value)
    return values


# ─── Task 1: rate limiting ────────────────────────────────────────────


def test_rate_limit_blocks_after_limit(tmp_path):
    client = _client(tmp_path, rate_limit_max_calls=3)
    for _ in range(3):
        result = _rpc(client, "tools/call",
                      {"name": "system_status", "arguments": {}})
        assert "error" not in result
    blocked = _rpc(client, "tools/call",
                   {"name": "system_status", "arguments": {}})
    assert "error" in blocked
    assert blocked["error"]["data"]["retry_after_seconds"] > 0


def test_rate_limit_error_includes_retry_after_seconds(tmp_path):
    client = _client(tmp_path, rate_limit_max_calls=2,
                     rate_limit_window_seconds=60)
    _rpc(client, "tools/call", {"name": "system_status", "arguments": {}})
    _rpc(client, "tools/call", {"name": "system_status", "arguments": {}})
    blocked = _rpc(client, "tools/call",
                   {"name": "system_status", "arguments": {}})
    assert "result" not in blocked
    error = blocked["error"]
    assert error["code"] == -32000
    data = error["data"]
    assert 0 < data["retry_after_seconds"] <= 60
    assert data["max_calls"] == 2


def test_rate_limit_is_per_tenant(tmp_path):
    """Different tenants have separate budgets (tenant from the principal)."""
    from verge.auth import TokenStore

    store = TokenStore(tmp_path.parent / "tokens")
    acme = store.issue("alice", "producer", "acme")
    globex = store.issue("bob", "producer", "globex")
    client = _client(tmp_path, rate_limit_max_calls=2)
    hdr_acme = {"Authorization": f"Bearer {acme.token}"}
    hdr_globex = {"Authorization": f"Bearer {globex.token}"}

    for _ in range(2):
        result = _rpc(client, "tools/call",
                      {"name": "system_status", "arguments": {}},
                      headers=hdr_acme)
        assert "error" not in result
    # acme exhausted its budget...
    blocked = _rpc(client, "tools/call",
                   {"name": "system_status", "arguments": {}},
                   headers=hdr_acme)
    assert "error" in blocked
    # ...but globex has a separate budget and is still allowed
    allowed = _rpc(client, "tools/call",
                   {"name": "system_status", "arguments": {}},
                   headers=hdr_globex)
    assert "error" not in allowed


def test_rate_limit_scopes_to_tools_call_only(tmp_path):
    """Only tools/call is rate limited; tools/list and initialize are not."""
    client = _client(tmp_path, rate_limit_max_calls=1)
    ok = _rpc(client, "tools/call", {"name": "system_status", "arguments": {}})
    assert "error" not in ok
    blocked = _rpc(client, "tools/call",
                   {"name": "system_status", "arguments": {}})
    assert "error" in blocked
    assert "error" not in _rpc(client, "tools/list")
    assert "error" not in _rpc(client, "initialize")


# ─── Task 2: Prometheus /metrics ──────────────────────────────────────


def test_metrics_scan_is_bounded(tmp_path, monkeypatch):
    """Audit A3: /metrics scanned up to 1,000,000 access-log entries on
    the event loop. The scan must be bounded (default 10,000) so a busy
    gateway cannot turn a metrics scrape into an unbounded traversal."""
    from verge import auth

    seen = {}
    original = auth.AccessLogger.recent

    def spy(self, limit=100, principal=None, tool=None):
        seen["limit"] = limit
        return original(self, limit=limit, principal=principal, tool=tool)

    monkeypatch.setattr(auth.AccessLogger, "recent", spy)
    client = _client(tmp_path)
    r = client.get("/metrics")
    assert r.status_code == 200
    assert seen["limit"] <= 10_000, (
        f"/metrics scanned {seen['limit']} access-log entries — the scan "
        "must be bounded"
    )


def test_metrics_endpoint_returns_prometheus_text(tmp_path):
    client = _client(tmp_path)
    _call(client, "system_status", {})
    r = client.get("/metrics")
    assert r.status_code == 200
    assert "text/plain" in r.headers["content-type"]
    text = r.text
    assert "# TYPE verge_requests_total counter" in text
    assert "# TYPE verge_request_duration_ms histogram" in text
    assert 'verge_request_duration_ms_bucket{le="100"}' in text
    assert 'verge_requests_total{tool="system_status",status="ok"}' in text
    # every sample line carries the verge_ prefix
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            assert line.startswith("verge_"), f"non-verge metric: {line}"


def test_metrics_include_request_counts_and_cache_hits(tmp_path):
    client = _client(tmp_path)
    _call(client, "submit_task", TASK)   # creates capability (1 LLM call)
    _call(client, "submit_task", TASK)   # registry cache hit (0 LLM calls)
    text = client.get("/metrics").text

    # request counters reflect the calls that were made
    assert 'verge_requests_total{tool="submit_task",status="ok"} 2' in text
    # cache hit / inference-avoidance counters from the usage tracker
    values = _plain_metrics(text)
    assert values["verge_cache_hits_total"] >= 1
    assert values["verge_llm_calls_avoided_total"] >= 1
    assert values["verge_capabilities"] >= 1
    assert values["verge_request_duration_ms_count"] == 2


# ─── Task 3: transparency in submit_task ──────────────────────────────


def test_submit_task_with_include_explanation_returns_sections(tmp_path):
    client = _client(tmp_path)
    result = _call(client, "submit_task", {**TASK, "include_explanation": True})
    assert result["status"] == "ok"
    explanation = result["explanation"]
    assert isinstance(explanation, dict)
    # routing decision
    assert explanation["routing"]["lane"] in ("registry", "generative")
    # capability details
    assert explanation["capability"]["id"] == result["capability_id"]
    # verification evidence
    assert isinstance(explanation["verification"], list)
    # execution metrics
    assert explanation["execution"]["duration_ms"] >= 0
    assert "llm_calls" in explanation["execution"]


def test_explanation_includes_honesty_sections(tmp_path):
    client = _client(tmp_path)
    result = _call(client, "submit_task", {**TASK, "include_explanation": True})
    explanation = result["explanation"]
    limits = explanation["what_this_does_not_prove"]
    assert isinstance(limits, list) and len(limits) >= 1
    assumptions = explanation["assumptions"]
    assert isinstance(assumptions, list) and len(assumptions) >= 1


def test_explanation_omitted_by_default(tmp_path):
    client = _client(tmp_path)
    result = _call(client, "submit_task", TASK)
    assert "explanation" not in result
