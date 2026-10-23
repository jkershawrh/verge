"""TDD — the event loop must not block on handler work.

Found live on the pilot (2026-10-23): submit_task with a real model
backend (EnMaaS, 30-120s for capability creation) blocked uvicorn's
event loop — /health starved, the liveness probe killed the pod
mid-request, and the client saw a dropped connection. The MCP endpoint
is async; its handler dispatch ran blocking sync work (engine, HTTP)
directly on the loop. The dispatch must run in a threadpool.

This test drives BOTH requests through ONE event loop (httpx ASGI
transport), which is the production topology a TestClient thread
cannot reproduce.
"""

import asyncio
import json
import time

import pytest

pytestmark = pytest.mark.unit


def test_health_stays_responsive_during_slow_handler(tmp_path, monkeypatch):
    import httpx

    from verge.backends.simulated import SimulatedBackend
    from verge.gateway import create_gateway
    from verge.wiring import build_engine

    class SlowBackend(SimulatedBackend):
        def __init__(self):
            from verge.backends.simulated import make_alpha

            alpha = make_alpha()
            super().__init__(alpha._identity, alpha._strategies)

        def solve(self, task, *, seed=0, now=None):
            time.sleep(2.0)  # simulate real model latency
            return super().solve(task, seed=seed, now=now)

    slow = SlowBackend()
    wired = build_engine(
        root=tmp_path / "registry", backend=slow,
        execution_log=tmp_path / "registry" / "executions.jsonl",
    )
    monkeypatch.setattr(
        "verge.wiring.build_engine", lambda **kwargs: wired,
    )
    app = create_gateway(token="t", verge_root=tmp_path / "registry")

    task = {
        "task_type": "data.string.normalize_email_list",
        "input": {"emails": ["  Alice@Example.COM "]},
        "input_schema": {"type": "object", "required": ["emails"],
            "properties": {"emails": {"type": "array", "items": {"type": "string"}}}},
        "output_schema": {"type": "object", "required": ["normalized"],
            "properties": {"normalized": {"type": "array", "items": {"type": "string"}}}},
        "example_input": {"emails": [" Bob@Example.COM "]},
        "example_expected": {"normalized": ["bob@example.com"]},
    }

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test",
        ) as client:
            submit_body = {
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "submit_task", "arguments": task},
            }
            submit_task = asyncio.create_task(client.post(
                "/mcp", json=submit_body,
                headers={"Authorization": "Bearer t"},
            ))
            await asyncio.sleep(0.4)  # the submit is now in its handler
            t0 = time.monotonic()
            health = await client.get("/health")
            elapsed = time.monotonic() - t0
            submit_response = await submit_task
            return health, elapsed, submit_response

    health, elapsed, submit_response = asyncio.run(scenario())
    assert health.status_code == 200
    assert elapsed < 0.8, (
        f"/health blocked for {elapsed:.2f}s while a handler was running "
        "— the event loop must not block on handler work"
    )
    assert submit_response.status_code == 200
    body = json.loads(submit_response.json()["result"]["content"][0]["text"])
    assert body.get("status") == "ok", body
