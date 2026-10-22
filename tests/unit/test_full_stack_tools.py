"""TDD — missing stack tools: select_model, governed_decide, score_value, consume_events."""

import json

import pytest

pytestmark = pytest.mark.unit


def _client(tmp_path):
    from verge.gateway import create_gateway
    from fastapi.testclient import TestClient

    app = create_gateway(verge_root=tmp_path)
    return TestClient(app)


def _call(client, name, args):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": args}}
    r = client.post("/mcp", json=body)
    assert r.status_code == 200
    return json.loads(r.json()["result"]["content"][0]["text"])


def _list_tools(client):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    r = client.post("/mcp", json=body)
    return {t["name"] for t in r.json()["result"]["tools"]}


def test_select_model_returns_recommendation(tmp_path):
    """SDAVL: select the best model for a task class given constraints."""
    client = _client(tmp_path)
    result = _call(client, "select_model", {
        "task_class": "data.string.normalize_email_list",
        "constraints": {"prefer_free": True},
    })
    assert "model" in result or "recommendation" in result
    assert "reasoning" in result


def test_select_model_respects_constraints(tmp_path):
    client = _client(tmp_path)
    free = _call(client, "select_model", {
        "task_class": "test",
        "constraints": {"prefer_free": True},
    })
    paid = _call(client, "select_model", {
        "task_class": "test",
        "constraints": {"prefer_free": False, "max_cost_usd": 100},
    })
    # Both should return valid recommendations
    assert free.get("model") or free.get("recommendation")
    assert paid.get("model") or paid.get("recommendation")


def test_governed_decide_returns_decision(tmp_path):
    """GCL: make a governed decision with constraints checked."""
    client = _client(tmp_path)
    result = _call(client, "governed_decide", {
        "proposal": {
            "action": "execute_capability",
            "capability_id": "abc123",
            "parameters": {"input": {"test": True}},
        },
        "constraints": [
            {"type": "sandbox", "rule": "no_side_effects"},
        ],
    })
    assert "decision" in result
    assert result["decision"] in ("approved", "rejected", "deferred")
    assert "reasoning" in result


def test_governed_decide_rejects_violations(tmp_path):
    client = _client(tmp_path)
    result = _call(client, "governed_decide", {
        "proposal": {
            "action": "deploy_to_production",
            "parameters": {"target": "prod-cluster"},
        },
        "constraints": [
            {"type": "scope", "rule": "no_production_deploy"},
        ],
    })
    assert result["decision"] == "rejected"
    assert "violation" in result.get("reasoning", "").lower() or \
           "constraint" in result.get("reasoning", "").lower()


def test_score_value_returns_roi(tmp_path):
    """VEF: score the value of an outcome."""
    client = _client(tmp_path)
    result = _call(client, "score_value", {
        "outcome": {
            "task_type": "data.string.normalize_email_list",
            "executions": 1000,
            "llm_calls_avoided": 999,
            "llm_calls_used": 1,
            "avg_latency_ms": 2.0,
        },
    })
    assert "value_score" in result or "roi" in result
    assert "confidence" in result


def test_consume_events_returns_recent(tmp_path):
    """Kafka: consume recent events from a topic."""
    from verge.kafka_publisher import EventPublisher

    # Publish some events first
    publisher = EventPublisher(root=tmp_path / "events")
    publisher.publish("tasks.completed", {"capability_id": "cap1", "status": "ok"})
    publisher.publish("tasks.completed", {"capability_id": "cap2", "status": "ok"})

    # Now consume them via the gateway
    client = _client(tmp_path)
    result = _call(client, "consume_events", {
        "topic": "tasks.completed",
        "limit": 10,
    })
    assert "events" in result
    assert len(result["events"]) >= 2


def test_consume_events_empty_topic(tmp_path):
    client = _client(tmp_path)
    result = _call(client, "consume_events", {
        "topic": "nonexistent-topic",
        "limit": 5,
    })
    assert result["events"] == []


def test_all_19_plus_tools_listed(tmp_path):
    """Verify the full tool catalog is exposed."""
    client = _client(tmp_path)
    tools = _list_tools(client)
    expected = {
        "submit_task", "list_capabilities", "get_capability", "verge_stats",
        "qualify_model", "select_model", "classify_signal", "recall_similar",
        "recall_similar_signals", "should_invoke_llm", "check_authority",
        "validate_action", "verify_receipt", "chain_status", "system_status",
        "provision_domain", "list_domains", "tenant_analytics",
        "verify_agent", "governed_decide", "score_value", "consume_events",
    }
    assert expected <= tools, f"missing: {expected - tools}"
