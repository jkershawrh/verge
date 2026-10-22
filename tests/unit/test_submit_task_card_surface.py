"""TDD — the MCP surface for card-gated qualification.

The registry and engine support evaluation-card references on capability
manifests (test_evaluation_card_adoption.py), but ``submit_task`` — the
only way an MCP client can create a capability — accepts no
``evaluation_card`` argument. Card-gated qualification is therefore
unreachable over MCP: a client cannot exercise the Phase 2 convergence
without this surface. Found while driving the Phase 2 exit demonstration
on the deployed pilot gateway.
"""

import json

import pytest

pytestmark = pytest.mark.unit

NOW = "2026-10-22T00:00:00Z"


def _task(task_type: str) -> dict:
    if task_type == "data.list.sort_words":
        return {
            "task_type": task_type,
            "input": {"words": ["  banana ", "apple"]},
            "input_schema": {
                "type": "object", "required": ["words"],
                "properties": {"words": {"type": "array", "items": {"type": "string"}}},
            },
            "output_schema": {
                "type": "object", "required": ["sorted"],
                "properties": {"sorted": {"type": "array", "items": {"type": "string"}}},
            },
            "example_input": {"words": [" cherry "]},
            "example_expected": {"sorted": ["cherry"]},
        }
    return {
        "task_type": task_type,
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


def _card_body(task_type: str) -> dict:
    return {
        "schema_version": "fabric.evaluation-card/v1",
        "issued_at": NOW,
        "mode": "development",
        "construct": {
            "kind": "capability-qualification",
            "task_type": task_type,
        },
        "evaluation": {
            "method": "example-based differential acceptance",
            "cases": 1,
        },
        "systems": [{"name": "verge-test"}],
        "uncertainty": {"wilson_95": [0.5, 1.0]},
        "holdout_policy": "none",
        "verdict": {"qualified": True, "authorizes_execution": False},
        "limits": ["development card; example-based acceptance only"],
    }


def _client(tmp_path, monkeypatch, *, require_cards: bool):
    from fastapi.testclient import TestClient

    from verge.gateway import create_gateway

    if require_cards:
        monkeypatch.setenv("VERGE_REQUIRE_EVALUATION_CARDS", "true")
    else:
        monkeypatch.delenv("VERGE_REQUIRE_EVALUATION_CARDS", raising=False)
    app = create_gateway(token="t", verge_root=tmp_path / "registry")
    return TestClient(app)


def _submit(client, task):
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": "submit_task", "arguments": task}},
        headers={"Authorization": "Bearer t"},
    )
    assert r.status_code == 200, r.text
    envelope = r.json()
    assert envelope.get("error") is None, envelope.get("error")
    return json.loads(envelope["result"]["content"][0]["text"])


def test_submit_task_carries_evaluation_card_to_qualification(
    tmp_path, monkeypatch
):
    from verge.hashing import digest_json

    # 1. Build and deposit a valid evaluation card for the card-demo task.
    card_body = _card_body("data.string.normalize_email_list")
    digest = digest_json(card_body)
    card = dict(card_body)
    card["card_sha256"] = digest
    cards_dir = tmp_path / "registry" / "evaluation-cards"
    cards_dir.mkdir(parents=True)
    (cards_dir / f"{digest}.json").write_text(json.dumps(card))

    client = _client(tmp_path, monkeypatch, require_cards=True)

    # 2. Without the card: honest block (candidate admitted, not qualified).
    blocked = _submit(client, _task("data.list.sort_words"))
    assert blocked["status"] == "error"
    assert "evaluation_card" in blocked["error"]

    # 3. With the card reference: qualification proceeds.
    task = _task("data.string.normalize_email_list")
    task["evaluation_card"] = {
        "card_digest": digest,
        "issued_at": NOW,
        "schema_version": "fabric.evaluation-card/v1",
    }
    ok = _submit(client, task)
    assert ok["status"] == "ok", ok.get("error")
    assert ok["created_capability"] is True

    # 4. The capability passes the card-gated qualification and is
    #    authorized (full lifecycle: candidate → qualified → authorized).
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": "get_capability",
                         "arguments": {"capability_id": ok["capability_id"]}}},
        headers={"Authorization": "Bearer t"},
    )
    cap = json.loads(r.json()["result"]["content"][0]["text"])
    assert cap["status"] == "authorized", cap
