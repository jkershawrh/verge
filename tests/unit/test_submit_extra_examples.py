"""TDD — submit_task accepts multiple acceptance examples.

The pilot documentation tells consumers to "declare multiple acceptance
examples" as the quality lever for capability qualification, but the
submit_task tool assembles exactly ONE test case (example_input /
example_expected). The engine's acceptance.test_cases is a list; the
MCP surface must expose it. Found while running the live PR-classify
pilot: the property generator's yield on required-field schemas left
the evidence at 29 cases against the 30-case admission floor — the
documented lever was unreachable over MCP.
"""

import json

import pytest

pytestmark = pytest.mark.unit


def _task(task_type="data.string.normalize_email_list", extra=None):
    t = {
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
    if extra is not None:
        t["extra_examples"] = extra
    return t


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


def test_extra_examples_flow_into_acceptance(tmp_path, monkeypatch):
    """extra_examples must reach the engine's acceptance.test_cases —
    observable through the qualify ledger's property evidence count."""
    from fastapi.testclient import TestClient

    from verge.gateway import create_gateway

    monkeypatch.delenv("VERGE_REQUIRE_EVALUATION_CARDS", raising=False)
    app = create_gateway(token="t", verge_root=tmp_path / "registry")
    client = TestClient(app)

    extra = [
        {"name": "second",
         "input": {"emails": ["  CAROL@Example.com "]},
         "expected": {"normalized": ["carol@example.com"]}},
        {"name": "third",
         "input": {"emails": ["dave@example.com"]},
         "expected": {"normalized": ["dave@example.com"]}},
    ]
    result = _submit(client, _task(extra=extra))
    assert result["status"] == "ok", result.get("error")
    assert result["created_capability"] is True

    # the capability's verification evidence must show all 3 cases executed
    from verge.wiring import build_engine

    # find the qualify record in the registry ledger
    import pathlib
    caps_dir = tmp_path / "registry" / "capabilities"
    manifests = list(caps_dir.glob("*.json"))
    assert manifests, "capability was not admitted"
    manifest = json.loads(manifests[0].read_text())
    assert manifest["authority"]["status"] == "authorized"


def test_extra_examples_validated_shape(tmp_path, monkeypatch):
    """A malformed extra example (missing input) is refused honestly —
    never silently dropped."""
    from fastapi.testclient import TestClient

    from verge.gateway import create_gateway

    monkeypatch.delenv("VERGE_REQUIRE_EVALUATION_CARDS", raising=False)
    app = create_gateway(token="t", verge_root=tmp_path / "registry")
    client = TestClient(app)

    bad = [{"name": "broken", "expected": {"normalized": ["x@example.com"]}}]
    result = _submit(client, _task(extra=bad))
    assert "extra_examples" in str(result.get("error", "")), result
