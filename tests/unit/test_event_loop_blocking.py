"""TDD — the event loop must not block on handler work.

Found live on the pilot (2026-10-23): submit_task with a real model
backend (EnMaaS, 30-120s for capability creation) blocked uvicorn's
event loop — /health starved, the liveness probe killed the pod
mid-request, and the client saw a dropped connection. The MCP endpoint
is async; its handler dispatch ran blocking sync work (engine, HTTP)
directly on the loop. The dispatch must run in a threadpool.

Audit A3 adds the two siblings of that defect: the REST submit route
(async route, blocking _submit_task call) and verge.mcp_server's
tools/call dispatch (sync handler call in an async route).

These tests drive BOTH requests through ONE event loop (httpx ASGI
transport), which is the production topology a TestClient thread
cannot reproduce. Timing is measured from BEFORE the submit starts:
when the loop is blocked, the health request cannot complete before
the slow submit does, which is exactly what the assertion catches.
"""

import asyncio
import json
import time

import pytest

pytestmark = pytest.mark.unit

TASK = {
    "task_type": "data.string.normalize_email_list",
    "input": {"emails": ["  Alice@Example.COM "]},
    "input_schema": {"type": "object", "required": ["emails"],
        "properties": {"emails": {"type": "array", "items": {"type": "string"}}}},
    "output_schema": {"type": "object", "required": ["normalized"],
        "properties": {"normalized": {"type": "array", "items": {"type": "string"}}}},
    "example_input": {"emails": [" Bob@Example.COM "]},
    "example_expected": {"normalized": ["bob@example.com"]},
}


class SlowBackend:
    """Simulated alpha backend with an artificial model latency."""

    def __init__(self, seconds: float):
        from verge.backends.simulated import make_alpha

        alpha = make_alpha()
        self._alpha = alpha
        self._seconds = seconds

    def identity(self):
        return self._alpha.identity()

    def reference(self, task_type, input_value):
        return self._alpha.reference(task_type, input_value)

    def solve(self, task, *, seed=0, now=None):
        time.sleep(self._seconds)  # simulate real model latency
        return self._alpha.solve(task, seed=seed, now=now)


def test_health_stays_responsive_during_slow_handler(tmp_path, monkeypatch):
    import httpx

    from verge.gateway import create_gateway
    from verge.wiring import build_engine

    wired = build_engine(
        root=tmp_path / "registry", backend=SlowBackend(2.0),
        execution_log=tmp_path / "registry" / "executions.jsonl",
    )
    monkeypatch.setattr(
        "verge.wiring.build_engine", lambda **kwargs: wired,
    )
    app = create_gateway(token="t", verge_root=tmp_path / "registry")

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test",
        ) as client:
            submit_body = {
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "submit_task", "arguments": TASK},
            }
            # Measure from BEFORE the submit: if the handler blocks the
            # loop, /health cannot complete before the 2 s submit does.
            start = time.monotonic()
            submit_task = asyncio.create_task(client.post(
                "/mcp", json=submit_body,
                headers={"Authorization": "Bearer t"},
            ))
            await asyncio.sleep(0.4)  # the submit is now in its handler
            health = await client.get("/health")
            health_done = time.monotonic()
            submit_response = await submit_task
            return health, health_done - start, submit_response

    health, overall, submit_response = asyncio.run(scenario())
    assert health.status_code == 200
    assert overall < 0.9, (
        f"/health only answered after {overall:.2f}s — the whole 2 s "
        "submit window — meaning the handler blocked the event loop"
    )
    assert submit_response.status_code == 200
    body = json.loads(submit_response.json()["result"]["content"][0]["text"])
    assert body.get("status") == "ok", body


def test_rest_submit_does_not_block_health(tmp_path, monkeypatch):
    """Audit A3: the REST submit handler is async but called the
    blocking _submit_task inline — the same defect fixed for /mcp.
    A slow REST submit must not starve /health on the same loop.
    """
    import httpx

    from verge.gateway import create_gateway
    from verge.wiring import build_engine

    wired = build_engine(
        root=tmp_path / "registry", backend=SlowBackend(2.0),
        execution_log=tmp_path / "registry" / "executions.jsonl",
    )
    monkeypatch.setattr(
        "verge.wiring.build_engine", lambda **kwargs: wired,
    )
    # Dead-fast probes: /health must not spend probe timeouts (hermetic
    # on every machine).
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda url, timeout=None: (_ for _ in ()).throw(OSError("dead")),
    )
    app = create_gateway(token="t", verge_root=tmp_path / "registry")

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test",
        ) as client:
            start = time.monotonic()
            submit_task = asyncio.create_task(client.post(
                "/api/v1/tasks", json=TASK,
                headers={"Authorization": "Bearer t"},
            ))
            await asyncio.sleep(0.4)  # the submit is now in its handler
            health = await client.get("/health")
            health_done = time.monotonic()
            submit_response = await submit_task
            return health, health_done - start, submit_response

    health, overall, submit_response = asyncio.run(scenario())
    assert health.status_code == 200
    assert overall < 0.9, (
        f"/health only answered after {overall:.2f}s — the whole 2 s "
        "REST submit window — REST handlers with blocking work must "
        "dispatch through the threadpool like /mcp"
    )
    assert submit_response.status_code == 200
    assert submit_response.json()["status"] == "ok"


def test_rest_get_routes_do_not_block_health(tmp_path, monkeypatch):
    """Audit A3 residual: REST GET handlers run blocking file IO
    (capability scans, domain-directory walks) directly on the event
    loop — the same defect class fixed for the submit routes. A slow
    /api/v1/domains read must not starve /health on the same loop."""
    import time as _time

    import httpx

    from verge.domain_kit import DomainKitProvisioner
    from verge.gateway import create_gateway
    from verge.wiring import build_engine

    wired = build_engine(
        root=tmp_path / "registry", backend=SlowBackend(0.05),
        execution_log=tmp_path / "registry" / "executions.jsonl",
    )
    monkeypatch.setattr(
        "verge.wiring.build_engine", lambda **kwargs: wired,
    )
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda url, timeout=None: (_ for _ in ()).throw(OSError("dead")),
    )

    def slow_list_domains(self):
        _time.sleep(1.5)
        return []

    monkeypatch.setattr(
        DomainKitProvisioner, "list_domains", slow_list_domains,
    )
    app = create_gateway(token="t", verge_root=tmp_path / "registry")

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test",
        ) as client:
            # Measure from BEFORE the GET starts: if the handler blocks
            # the loop, /health cannot complete before the 1.5 s scan
            # does (and the await below itself waits out the block).
            start = _time.monotonic()
            get = asyncio.create_task(client.get(
                "/api/v1/domains",
                headers={"Authorization": "Bearer t"},
            ))
            await asyncio.sleep(0.3)  # the GET is now inside its scan
            health = await client.get("/health")
            health_done = _time.monotonic()
            get_response = await get
            return health, health_done - start, get_response

    health, health_latency, get_response = asyncio.run(scenario())
    assert health.status_code == 200
    assert health_latency < 0.7, (
        f"/health answered only {health_latency:.2f}s in — the blocking "
        "domains scan starved the event loop; REST GET handlers must "
        "dispatch their file IO through the threadpool like the rest"
    )
    assert get_response.status_code == 200
    assert get_response.json()["domains"] == []


def test_mcp_server_dispatch_does_not_block_health(tmp_path):
    """Audit A3: verge.mcp_server's tools/call ran the blocking handler
    synchronously in the async route — same defect, other surface. A
    slow submit on the standalone MCP server must not starve /health."""
    import httpx

    from verge.mcp_server import create_app

    app = create_app(registry_root=tmp_path, backend=SlowBackend(1.5),
                     now="2026-10-21T00:00:00Z")

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test",
        ) as client:
            submit_body = {
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "verge_submit_task",
                           "arguments": TASK},
            }
            start = time.monotonic()
            submit_task = asyncio.create_task(client.post(
                "/mcp", json=submit_body))
            await asyncio.sleep(0.3)  # the submit is now in its handler
            health = await client.get("/health")
            health_done = time.monotonic()
            submit_response = await submit_task
            return health, health_done - start, submit_response

    health, overall, submit_response = asyncio.run(scenario())
    assert health.status_code == 200
    assert overall < 0.7, (
        f"/health only answered after {overall:.2f}s — the whole 1.5 s "
        "submit window — mcp_server must dispatch blocking handlers via "
        "the threadpool"
    )
    assert submit_response.status_code == 200
    body = json.loads(submit_response.json()["result"]["content"][0]["text"])
    assert body.get("status") == "ok", body
