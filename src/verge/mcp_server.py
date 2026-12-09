"""VERGE MCP server — consumable capability access for any MCP client.

JSON-RPC 2.0 over POST /mcp (the ecosystem's multi-agent-quickstart MCP
contract shape). Exposes the wired engine over a PERSISTENT registry so
producers (any agent) can:

  - submit tasks: cache hit → verified execution at zero LLM; miss → the
    configured backend proposes, verification gates, capability admitted
  - list and inspect capabilities (manifests, verification kinds, status)
  - read registry + cost stats

Deliberately NOT exposed via MCP: revocation and promotion (admin/governed
operations — they require authenticated principals, R-16; keep them behind
your ops surface, not a producer-facing tool API).

Run (simulated backend, persistent root):
    uv run uvicorn verge.mcp_server:app --port 8790
Or programmatically:
    from verge.mcp_server import create_app
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from verge.gateway import (
    RequestBodyTooLarge,
    _body_too_large_jsonrpc,
    _error_reference,
    _read_json,
)

logger = logging.getLogger(__name__)

_TOOLS = [
    {
        "name": "verge_submit_task",
        "description": (
            "Submit a typed task. On a registry hit the task executes a "
            "verified capability with zero LLM calls; on a miss the "
            "configured backend proposes a solution which must pass "
            "verification before it is admitted as a reusable capability. "
            "Provide example_input + example_expected as the acceptance "
            "criteria."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["task_type", "input", "input_schema",
                         "output_schema", "example_input",
                         "example_expected"],
            "properties": {
                "task_type": {"type": "string"},
                "input": {"description": "The task payload"},
                "input_schema": {"type": "object"},
                "output_schema": {"type": "object"},
                "example_input": {"description": "Acceptance example input"},
                "example_expected": {
                    "description": "Acceptance example expected output"
                },
            },
        },
    },
    {
        "name": "verge_list_capabilities",
        "description": "List capabilities in the registry (id, family, "
                       "status).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "verge_get_capability",
        "description": "Inspect one capability: manifest summary, "
                       "verification evidence kinds, provenance.",
        "inputSchema": {
            "type": "object",
            "required": ["capability_id"],
            "properties": {"capability_id": {"type": "string"}},
        },
    },
    {
        "name": "verge_stats",
        "description": "Registry and cost statistics.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _text(payload: dict) -> list:
    return [{"type": "text", "text": json.dumps(payload, default=str)}]


def create_app(
    *,
    registry_root: Path,
    backend=None,
    now: str | None = None,
    token: str | None = None,
) -> FastAPI:
    """Build the MCP server app over a persistent wired engine.

    ``token``: when set, POST /mcp requires ``Authorization: Bearer
    <token>`` and fails CLOSED (401) otherwise; /health stays open for
    probes. When None (dev/hermetic mode) no gate is applied.

    Request bodies are capped (VERGE_MAX_BODY_BYTES via the shared
    gateway helper — 1 MiB default, 413 on overflow) and blocking tool
    handlers dispatch through a threadpool so the event loop stays
    responsive; handler failures return a generic internal error with a
    server-side log reference, never exception detail."""
    import hmac as _hmac

    from verge.backends import make_alpha
    from verge.wiring import build_engine

    wired = build_engine(
        root=Path(registry_root),
        backend=backend or make_alpha(),
        execution_log=Path(registry_root) / "executions.jsonl",
    )
    engine = wired.engine
    registry = wired.registry

    def _submit(arguments: dict) -> dict:
        required = ["task_type", "input", "input_schema", "output_schema",
                    "example_input", "example_expected"]
        missing = [k for k in required if k not in arguments]
        if missing:
            return {"status": "rejected",
                    "error": f"missing required arguments: {missing}"}
        task = {
            "task_id": f"mcp-{_digest(arguments)[:12]}-0000-4000-8000-000000000000",
            "task_type": arguments["task_type"],
            "contract_version": "1.0.0",
            "input": arguments["input"],
            "input_schema": arguments["input_schema"],
            "output_schema": arguments["output_schema"],
            "acceptance": {
                "properties": [{
                    "description": "matches the declared example semantics",
                    "kind": "differential", "expression": None,
                }],
                "test_cases": [{
                    "name": "example",
                    "input": arguments["example_input"],
                    "expected": arguments["example_expected"],
                }],
            },
            "provenance": {"origin": "agent", "created_at": now},
        }
        result = engine.submit(task, now=now, seed=0)
        return {
            "status": result.status,
            "output": result.output,
            "lane": result.lane,
            "capability_id": result.capability_id,
            "created_capability": result.created_capability,
            "llm_calls": result.llm_calls,
            "error": result.error,
        }

    def _list_capabilities(_: dict) -> dict:
        capabilities = []
        for path in sorted(registry.capabilities_dir.glob("*.json")):
            try:
                manifest = json.loads(path.read_text())
            except ValueError:
                continue
            capabilities.append({
                "capability_id": manifest["capability_id"],
                "task_type": manifest["task_signature"]["task_type"],
                "name": manifest["name"],
                "status": manifest["authority"]["status"],
            })
        return {"capabilities": capabilities}

    def _get_capability(arguments: dict) -> dict:
        manifest = registry.get(arguments["capability_id"])
        if manifest is None:
            return {"error": "unknown capability_id"}
        return {
            "capability_id": manifest["capability_id"],
            "task_type": manifest["task_signature"]["task_type"],
            "name": manifest["name"],
            "status": manifest["authority"]["status"],
            "verification": [
                {"kind": v["kind"], "verdict": v["verdict"]}
                for v in manifest.get("verification", [])
            ],
            "created_by": manifest["provenance"]["created_by"],
            "opset_version": manifest["implementation"]["opset_version"],
        }

    def _stats(_: dict) -> dict:
        manifests = _list_capabilities({})["capabilities"]
        return {
            "capabilities": len(manifests),
            "families": len({m["task_type"] for m in manifests}),
            "cost": engine.cost_ledger.totals(),
        }

    handlers = {
        "verge_submit_task": _submit,
        "verge_list_capabilities": _list_capabilities,
        "verge_get_capability": _get_capability,
        "verge_stats": _stats,
    }

    app = FastAPI(title="verge-mcp", version="0.1.0")

    @app.get("/health")
    async def health():
        return {"status": "ok", "capabilities": _stats({})["capabilities"]}

    def _authorized(request: Request) -> bool:
        if token is None:
            return True
        header = request.headers.get("authorization", "")
        scheme, _, value = header.partition(" ")
        if scheme.lower() != "bearer" or not value:
            return False
        return _hmac.compare_digest(value, token)

    @app.post("/mcp")
    async def mcp(request: Request):
        if not _authorized(request):
            return JSONResponse(
                {"jsonrpc": "2.0", "id": None,
                 "error": {"code": -32001, "message": "unauthorized"}},
                status_code=401,
            )
        try:
            body = await _read_json(request)
        except RequestBodyTooLarge as exc:
            return _body_too_large_jsonrpc(exc.max_bytes)
        request_id = body.get("id")
        method = body.get("method")

        if method == "initialize":
            return {
                "jsonrpc": "2.0", "id": request_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "verge-mcp", "version": "0.1.0"},
                },
            }
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": request_id,
                    "result": {"tools": _TOOLS}}
        if method == "tools/call":
            params = body.get("params") or {}
            name = params.get("name")
            handler = handlers.get(name)
            if handler is None:
                return JSONResponse({
                    "jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32602,
                              "message": f"unknown tool: {name}"},
                })
            try:
                # Handlers run blocking work (engine.submit reads and
                # writes the registry); dispatch in a threadpool so the
                # event loop stays responsive while a submit is in
                # flight — the same fix the gateway /mcp route already
                # has (audit A3).
                payload = await run_in_threadpool(
                    handler, params.get("arguments") or {}
                )
            except Exception:
                # Audit A6: tool errors are results, not crashes — but
                # the caller sees a generic error with a reference id;
                # internal detail stays in server logs.
                ref = _error_reference()
                logger.exception("mcp_server tools/call %s failed (ref=%s)",
                                 name, ref)
                payload = {"error": f"internal error (ref: {ref})"}
            return {"jsonrpc": "2.0", "id": request_id,
                    "result": {"content": _text(payload)}}
        return JSONResponse({
            "jsonrpc": "2.0", "id": request_id,
            "error": {"code": -32601, "message": f"unknown method: {method}"},
        })

    return app


def _digest(value: dict) -> str:
    from verge.hashing import digest_json

    return digest_json(value)


app = None  # created via create_app(registry_root=...)


def main() -> None:
    """CLI entry: serve with a persistent registry at VERGE_ROOT.

    Fails CLOSED when VERGE_MCP_TOKEN is not set — an unauthenticated
    producer surface must never start by accident."""
    import os

    import uvicorn

    token = os.environ.get("VERGE_MCP_TOKEN")
    if not token:
        raise SystemExit(
            "VERGE_MCP_TOKEN is required (the MCP surface fails closed "
            "without an authentication token)"
        )
    root = Path(os.environ.get("VERGE_ROOT", Path.home()
                               / ".verge-registry"))
    root.mkdir(parents=True, exist_ok=True)
    application = create_app(registry_root=root, token=token)
    host = os.environ.get("VERGE_HOST", "0.0.0.0")
    uvicorn.run(application, host=host,
                port=int(os.environ.get("VERGE_MCP_PORT", "8790")))


if __name__ == "__main__":
    main()
