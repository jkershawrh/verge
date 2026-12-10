"""TDD — residual gateway mechanics from the 2026-12-09 deep analysis.

Three small-but-real defects the audit found in the gateway shell:

1. **Explanation mislabeling**: `_build_explanation` put the engine's
   live authorized-family SET into a field named ``task_type`` when the
   registry lane served a task — so routing explanations never named
   the task's own type and leaked an engine-private attribute.
2. **Task-id collisions**: gateway task ids are
   ``gw-{int(time.time()*1000)}-...`` — two submits inside the same
   wall-clock millisecond share an id, silently merging their cost-ledger
   accounting.
3. **Unproven "conservative" claims**: `score_value` presented fixed
   placeholder constants ($0.01/call, 3s/call) as "(conservative)"
   without provenance — the register's own discipline forbids
   presenting unmeasured numbers as measured-something.
"""

import json

import pytest

pytestmark = pytest.mark.unit

NOW = "2026-10-21T00:00:00Z"

TASK = {
    "task_type": "data.string.normalize_email_list",
    "input": {"emails": ["  Alice@Example.COM "]},
    "input_schema": {"type": "object", "required": ["emails"],
                     "properties": {"emails": {"type": "array",
                                               "items": {"type": "string"}}}},
    "output_schema": {"type": "object", "required": ["normalized"],
                      "properties": {"normalized": {"type": "array",
                                                    "items": {"type": "string"}}}},
    "example_input": {"emails": [" Bob@Example.COM "]},
    "example_expected": {"normalized": ["bob@example.com"]},
    "provenance": {"origin": "test", "created_at": NOW},
}


def _client(tmp_path, monkeypatch):
    """A gateway over real wiring (simulated alpha backend), with the
    engine built once so each test's submits share one registry."""
    from fastapi.testclient import TestClient

    from verge.gateway import create_gateway
    from verge.backends.simulated import make_alpha
    from verge.wiring import build_engine

    wired = build_engine(
        root=tmp_path / "registry", backend=make_alpha(),
        execution_log=tmp_path / "registry" / "executions.jsonl",
    )
    monkeypatch.setattr("verge.wiring.build_engine",
                        lambda **kwargs: wired)
    app = create_gateway(token="t", verge_root=tmp_path / "registry")
    return TestClient(app)


def _tools_call(client, name, arguments, token="t"):
    response = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": name, "arguments": arguments}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text
    return json.loads(response.json()["result"]["content"][0]["text"])


def test_explanation_routing_names_the_actual_task_type(tmp_path, monkeypatch):
    """First submit creates+authorizes the family capability (oracle
    present); the second submit is served from the registry lane with
    an explanation. ``routing.task_type`` must be the TASK's type — a
    string — and the live authorized-family set belongs in an honestly
    named ``authorized_families`` list, not mislabeled as task_type."""
    client = _client(tmp_path, monkeypatch)

    created = _tools_call(client, "submit_task",
                          {**TASK, "include_explanation": True})
    assert created.get("status") == "ok", created

    served = _tools_call(client, "submit_task",
                         {**TASK, "include_explanation": True})
    assert served.get("status") == "ok", served
    assert json.loads(
        json.dumps(served)
    ).get("explanation") is not None, served
    routing = served["explanation"]["routing"]
    assert routing["lane"] == "registry", routing
    assert routing["task_type"] == "data.string.normalize_email_list", (
        f"routing.task_type must name THIS task's type; got "
        f"{routing['task_type']!r}"
    )
    families = routing.get("authorized_families")
    assert families == ["data.string.normalize_email_list"], routing


def test_task_ids_are_unique_within_the_same_clock_millisecond(
    tmp_path, monkeypatch,
):
    """Two submits inside one wall-clock millisecond must still get
    distinct gateway task ids — the audit found the ids are
    millisecond-derived, so same-ms submits merge their cost-ledger
    accounting. The clock is frozen to the same millisecond for the
    whole test to make the collision deterministic."""
    monkeypatch.setattr("verge.gateway.time.time",
                        lambda: 1700000000.123)
    client = _client(tmp_path, monkeypatch)

    first = _tools_call(client, "submit_task", {**TASK})
    second = _tools_call(client, "submit_task", {**TASK})
    assert first.get("status") == "ok", first
    assert second.get("status") == "ok", second
    assert "task_id" in first and "task_id" in second, (first, second)
    assert first["task_id"] != second["task_id"], (
        f"same-millisecond submits share task id {first['task_id']!r} — "
        "cost accounting for the two Tasks merges"
    )


def test_score_value_states_its_assumptions_are_fixed_placeholders(
    tmp_path, monkeypatch,
):
    """The $0.01/call and 3s/call figures are hardcoded placeholders,
    not measured pricing — the tool must say exactly that instead of
    presenting them as "(conservative)", a provenance claim the
    register cannot back with evidence."""
    client = _client(tmp_path, monkeypatch)
    scored = _tools_call(client, "score_value", {
        "outcome": {
            "executions": 100,
            "llm_calls_avoided": 90,
            "llm_calls_used": 10,
            "avg_latency_ms": 4,
        },
    })
    assert scored.get("value_score") == 90.0, scored
    assumptions = scored.get("assumptions")
    assert assumptions, scored
    plain = json.dumps(assumptions)
    assert "fixed placeholder" in plain, assumptions
    assert "conservative" not in plain, assumptions
