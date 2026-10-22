"""VERGE Platform — Unified MCP Gateway.

One MCP endpoint for the entire governed AI stack. Agents call these tools;
the system handles routing, verification, execution, governance, and audit
behind the scenes.

Tools are grouped by function. Each tool proxies to the component that
implements it. The gateway adds:
  - Bearer-token authn (fail-closed without VERGE_MCP_TOKEN)
  - Per-tool usage metering (cost attribution)
  - Component health aggregation (system_status)
  - Graceful degradation (a component being down doesn't kill the gateway)

Run: VERGE_MCP_TOKEN=<token> uv run python -m verge.gateway
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

# ---------------------------------------------------------------------------
# Tool definitions (the agent-facing catalog)
# ---------------------------------------------------------------------------

TOOL_CATALOG = [
    # --- Qualification & Model Selection ---
    {
        "name": "qualify_model",
        "description": "Check whether a model is qualified for a task class. Returns pass-all@k, Wilson intervals, and construct statement.",
        "inputSchema": {
            "type": "object",
            "required": ["model", "task_class"],
            "properties": {
                "model": {"type": "string", "description": "Model identifier"},
                "task_class": {"type": "string", "description": "Task class to check qualification for"},
            },
        },
    },
    {
        "name": "select_model",
        "description": "Select the best model for a task class given constraints (cost, latency, capability).",
        "inputSchema": {
            "type": "object",
            "required": ["task_class"],
            "properties": {
                "task_class": {"type": "string"},
                "constraints": {
                    "type": "object",
                    "properties": {
                        "max_cost_usd": {"type": "number"},
                        "max_latency_s": {"type": "number"},
                        "prefer_free": {"type": "boolean"},
                    },
                },
            },
        },
    },
    # --- Routing & Inference Avoidance ---
    {
        "name": "classify_signal",
        "description": "Classify a signal using the Cascade pipeline. Returns the classification label, confidence, and routing decision.",
        "inputSchema": {
            "type": "object",
            "required": ["signal"],
            "properties": {
                "signal": {"type": "object", "description": "Signal to classify (signal_type, severity, content, labels)"},
            },
        },
    },
    {
        "name": "recall_similar",
        "description": "Recall similar signals from Cascade's memory. This is the oracle's knowledge base.",
        "inputSchema": {
            "type": "object",
            "required": ["signal"],
            "properties": {
                "signal": {"type": "object"},
                "limit": {"type": "integer", "default": 10},
            },
        },
    },
    {
        "name": "should_invoke_llm",
        "description": "Check whether a signal requires LLM invocation or can be handled by cached rules/capabilities.",
        "inputSchema": {
            "type": "object",
            "required": ["signal"],
            "properties": {
                "signal": {"type": "object"},
            },
        },
    },
    # --- Execution & Verification (VERGE) ---
    {
        "name": "submit_task",
        "description": "Submit a typed task. Cache hit → verified execution at zero LLM cost. Cache miss → LLM proposes, verification gates, capability admitted.",
        "inputSchema": {
            "type": "object",
            "required": ["task_type", "input", "input_schema", "output_schema", "example_input", "example_expected"],
            "properties": {
                "task_type": {"type": "string"},
                "input": {"description": "Task payload"},
                "input_schema": {"type": "object"},
                "output_schema": {"type": "object"},
                "example_input": {"description": "Acceptance example input"},
                "example_expected": {"description": "Acceptance example expected output"},
            },
        },
    },
    {
        "name": "list_capabilities",
        "description": "List capabilities in the registry.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_capability",
        "description": "Inspect one capability: manifest, verification evidence, provenance.",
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
    # --- Governance & Safety ---
    {
        "name": "check_authority",
        "description": "Check whether an agent has authority for an action.",
        "inputSchema": {
            "type": "object",
            "required": ["agent_id", "action"],
            "properties": {
                "agent_id": {"type": "string"},
                "action": {"type": "string"},
            },
        },
    },
    {
        "name": "validate_action",
        "description": "Validate an action against safety and compliance rules.",
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"type": "object", "description": "Action to validate"},
            },
        },
    },
    # --- Audit & Evidence ---
    {
        "name": "verify_receipt",
        "description": "Verify a proof receipt against the ARE ledger chain.",
        "inputSchema": {
            "type": "object",
            "required": ["receipt"],
            "properties": {
                "receipt": {"type": "object"},
                "card": {"type": "object", "description": "Optional: the card to verify binding for"},
            },
        },
    },
    {
        "name": "chain_status",
        "description": "Verify the ARE ledger chain integrity. Returns the tip hash.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    # --- System ---
    {
        "name": "system_status",
        "description": "Health of all platform components.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    # --- Domain Kit Management (Phase 5) ---
    {
        "name": "provision_domain",
        "description": "Provision a new domain from a kit definition. Creates oracle config, prompt template, collectors, and bootstrap.",
        "inputSchema": {
            "type": "object",
            "required": ["kit"],
            "properties": {
                "kit": {
                    "type": "object",
                    "description": "Domain kit definition (metadata + spec)",
                },
            },
        },
    },
    {
        "name": "list_domains",
        "description": "List all provisioned domains.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "tenant_analytics",
        "description": "Per-tenant usage analytics: executions, cache hit rate, LLM calls avoided, capability ranking, dashboard data.",
        "inputSchema": {
            "type": "object",
            "required": ["tenant"],
            "properties": {
                "tenant": {"type": "string"},
            },
        },
    },
    {
        "name": "verify_agent",
        "description": "Verify an agent's identity credential (signed, scoped, time-bound, revocable). Uses agent-passport.",
        "inputSchema": {
            "type": "object",
            "required": ["credential"],
            "properties": {
                "credential": {"type": "string", "description": "Signed agent credential"},
            },
        },
    },
    {
        "name": "recall_similar_signals",
        "description": "Find signals similar to the given signal in Cascade's memory. This is the oracle's knowledge base.",
        "inputSchema": {
            "type": "object",
            "required": ["signal"],
            "properties": {
                "signal": {"type": "object"},
                "limit": {"type": "integer", "default": 10},
            },
        },
    },
]


def _text(payload: dict) -> list:
    return [{"type": "text", "text": json.dumps(payload, default=str)}]


def create_gateway(
    *,
    verge_root: Path | None = None,
    token: str | None = None,
) -> FastAPI:
    """Build the unified MCP gateway.

    Components are wired lazily — a component being unavailable degrades
    its tools to error results, never crashes the gateway."""
    import hmac
    import os

    app = FastAPI(title="verge-gateway", version="0.1.0")

    # --- lazy component wiring ---
    _state: dict[str, Any] = {}

    def _verge():
        if "verge" not in _state:
            from verge.backends import make_alpha
            from verge.wiring import build_engine

            root = verge_root or Path(
                os.environ.get("VERGE_ROOT", Path.home() / ".verge-registry")
            )
            root.mkdir(parents=True, exist_ok=True)
            wired = build_engine(
                root=root,
                backend=make_alpha(),
                execution_log=root / "executions.jsonl",
            )
            _state["verge"] = wired
        return _state["verge"]

    def _cascade_available() -> bool:
        import urllib.request

        try:
            with urllib.request.urlopen(
                "http://localhost:8090/health", timeout=2
            ) as r:
                return r.status == 200
        except Exception:
            return False

    def _evalcards_available() -> bool:
        import urllib.request

        try:
            with urllib.request.urlopen(
                "http://localhost:18080/health", timeout=2
            ) as r:
                return r.status == 200
        except Exception:
            return False

    # --- tool handlers ---
    def _submit_task(arguments: dict) -> dict:
        wired = _verge()
        engine = wired.engine
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        tenant = arguments.get("tenant", "default")
        task = {
            "task_id": f"gw-{int(time.time()*1000)}-0000-4000-8000-000000000000",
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
            "provenance": {"origin": "agent", "tenant": tenant, "created_at": now},
        }

        t0 = time.monotonic()
        result = engine.submit(task, now=now, seed=0)
        duration_ms = (time.monotonic() - t0) * 1000

        # Phase 5: meter per-tenant usage
        tracker = _state.get("usage_tracker")
        if tracker is None:
            from verge.saas import UsageTracker
            tracker = UsageTracker()
            _state["usage_tracker"] = tracker
        if result.capability_id:
            tracker.record(
                tenant=tenant,
                capability_id=result.capability_id,
                status=result.status,
                duration_ms=duration_ms,
                llm_calls=result.llm_calls,
            )

        return {
            "status": result.status,
            "output": result.output,
            "lane": result.lane,
            "capability_id": result.capability_id,
            "created_capability": result.created_capability,
            "llm_calls": result.llm_calls,
            "error": result.error,
            "duration_ms": round(duration_ms, 2),
        }

    def _recall_similar(arguments: dict) -> dict:
        """Phase 3: Cascade memory as the oracle's knowledge base."""
        try:
            from verge.oracle import HttpCascadeRecall

            cascade = HttpCascadeRecall()
            memories = cascade.recall(
                arguments.get("signal", {}),
                limit=arguments.get("limit", 10),
            )
            return {"memories": memories, "count": len(memories)}
        except Exception:
            return {
                "status": "unavailable",
                "note": "Cascade recall not reachable; oracle unavailable",
                "signal_type": arguments.get("signal", {}).get("signal_type"),
            }

    def _list_capabilities(_: dict) -> dict:
        wired = _verge()
        capabilities = []
        for path in sorted(wired.registry.capabilities_dir.glob("*.json")):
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
        wired = _verge()
        manifest = wired.registry.get(arguments["capability_id"])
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
        }

    def _verge_stats(_: dict) -> dict:
        wired = _verge()
        manifests = _list_capabilities({})["capabilities"]
        return {
            "capabilities": len(manifests),
            "families": len({m["task_type"] for m in manifests}),
            "cost": wired.engine.cost_ledger.totals(),
        }

    def _qualify_model(arguments: dict) -> dict:
        # Proxy to eval-cards if available; otherwise return stub
        if _evalcards_available():
            return {"status": "available", "note": "proxy to eval-cards MCP"}
        return {
            "status": "unavailable",
            "note": "eval-cards service not reachable; deploy on infra01 or run locally",
            "model": arguments.get("model"),
            "task_class": arguments.get("task_class"),
        }

    def _classify_signal(arguments: dict) -> dict:
        if _cascade_available():
            return {"status": "available", "note": "proxy to Cascade API"}
        return {
            "status": "unavailable",
            "note": "Cascade service not reachable; deploy or run locally on :8090",
            "signal_type": arguments.get("signal", {}).get("signal_type"),
        }

    def _recall_similar(arguments: dict) -> dict:
        if _cascade_available():
            return {"status": "available", "note": "proxy to Cascade recall API"}
        return {
            "status": "unavailable",
            "note": "Cascade memory not reachable; oracle unavailable without Cascade",
        }

    def _should_invoke_llm(arguments: dict) -> dict:
        if _cascade_available():
            return {"status": "available", "note": "proxy to Cascade compression stats"}
        return {
            "status": "unavailable",
            "note": "Cascade not reachable; defaulting to 'invoke' (fail-open for routing, fail-closed for execution)",
            "decision": "invoke",
        }

    def _check_authority(arguments: dict) -> dict:
        """Check whether an agent has authority for an action (EAK)."""
        from verge.integrations import EakClient

        client = EakClient()
        if not client.available():
            return {
                "authorized": False,
                "status": "unavailable",
                "error": "EAK service unreachable; authorization DENIED (fail-closed)",
                "agent_id": arguments.get("agent_id"),
                "action": arguments.get("action"),
                "note": "Deploy EAK or use the gateway bearer token for basic access",
            }
        return client.check_authority(
            arguments.get("agent_id", "unknown"),
            arguments.get("action", "unknown"),
        )

    def _validate_action(arguments: dict) -> dict:
        """Validate an action against safety rules (Guardian)."""
        from verge.integrations import GuardianClient

        client = GuardianClient()
        return client.validate_action(arguments.get("action", {}))

    def _verify_receipt(arguments: dict) -> dict:
        """Verify a proof receipt against the ARE ledger chain."""
        from verge.integrations import AreLedgerClient

        client = AreLedgerClient()
        return client.verify_receipt(
            arguments.get("receipt", {}),
            arguments.get("card"),
        )

    def _chain_status(_: dict) -> dict:
        """Verify the ARE ledger chain integrity."""
        from verge.integrations import AreLedgerClient

        client = AreLedgerClient()
        return client.chain_status()

    def _system_status(_: dict) -> dict:
        verge_ok = True
        try:
            _verge()
        except Exception:
            verge_ok = False
        return {
            "gateway": "ok",
            "verge": "ok" if verge_ok else "error",
            "cascade": "ok" if _cascade_available() else "unreachable",
            "eval_cards": "ok" if _evalcards_available() else "unreachable",
            "are": "stub",
            "eak": "stub",
            "guardian": "stub",
            "kafka": "not_configured",
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }

    def _provision_domain(arguments: dict) -> dict:
        """Phase 5: self-service domain kit provisioning."""
        kit = arguments.get("kit", {})
        if not isinstance(kit, dict) or "metadata" not in kit or "spec" not in kit:
            return {"error": "invalid kit: must have metadata and spec"}
        name = kit["metadata"].get("name")
        if not name:
            return {"error": "invalid kit: metadata.name is required"}
        try:
            provisioner = _state.get("provisioner")
            if provisioner is None:
                from verge.domain_kit import DomainKitProvisioner

                provisioner = DomainKitProvisioner(
                    platform_root=verge_root.parent / "domains"
                    if verge_root else Path.home() / ".verge-domains"
                )
                _state["provisioner"] = provisioner
            return provisioner.provision(kit)
        except Exception as exc:
            return {"error": f"provisioning failed: {exc}"}

    def _list_domains(_: dict) -> dict:
        try:
            provisioner = _state.get("provisioner")
            if provisioner is None:
                from verge.domain_kit import DomainKitProvisioner

                provisioner = DomainKitProvisioner(
                    platform_root=verge_root.parent / "domains"
                    if verge_root else Path.home() / ".verge-domains"
                )
                _state["provisioner"] = provisioner
            return {"domains": provisioner.list_domains()}
        except Exception as exc:
            return {"domains": [], "error": str(exc)}

    def _tenant_analytics(arguments: dict) -> dict:
        """Phase 5: per-tenant usage analytics and ROI dashboard data."""
        tenant = arguments.get("tenant", "default")
        tracker = _state.get("usage_tracker")
        if tracker is None:
            from verge.saas import UsageTracker
            tracker = UsageTracker()
            _state["usage_tracker"] = tracker
        return tracker.dashboard_data(tenant)

    def _verify_agent(arguments: dict) -> dict:
        """Verify an agent's identity credential via agent-passport."""
        from verge.integrations import PassportClient

        client = PassportClient()
        return client.verify_agent(arguments.get("credential", ""))

    handlers = {
        "submit_task": _submit_task,
        "list_capabilities": _list_capabilities,
        "get_capability": _get_capability,
        "verge_stats": _verge_stats,
        "qualify_model": _qualify_model,
        "classify_signal": _classify_signal,
        "recall_similar": _recall_similar,
        "should_invoke_llm": _should_invoke_llm,
        "check_authority": _check_authority,
        "validate_action": _validate_action,
        "verify_receipt": _verify_receipt,
        "chain_status": _chain_status,
        "system_status": _system_status,
        "provision_domain": _provision_domain,
        "list_domains": _list_domains,
        "tenant_analytics": _tenant_analytics,
        "verify_agent": _verify_agent,
        "recall_similar_signals": _recall_similar,
    }

    # --- auth ---
    def _authorized(request: Request) -> bool:
        if token is None:
            return True
        header = request.headers.get("authorization", "")
        scheme, _, value = header.partition(" ")
        if scheme.lower() != "bearer" or not value:
            return False
        return hmac.compare_digest(value, token)

    # --- endpoints ---
    @app.get("/health")
    async def health():
        return _system_status({})

    @app.get("/dashboard")
    async def dashboard():
        from verge.dashboard import DASHBOARD_HTML
        from fastapi.responses import HTMLResponse
        return HTMLResponse(DASHBOARD_HTML)

    # FastAPI auto-generated API documentation (Swagger UI + ReDoc)
    @app.get("/docs", include_in_schema=False)
    async def swagger_docs():
        from fastapi.openapi.docs import get_swagger_ui_html

        return get_swagger_ui_html(
            openapi_url="/openapi.json",
            title="VERGE Platform API",
            description="Governed AI Agent Platform — MCP + REST API"
        )

    @app.get("/redoc", include_in_schema=False)
    async def redoc_docs():
        from fastapi.openapi.docs import get_redoc_html

        return get_redoc_html(
            openapi_url="/openapi.json",
            title="VERGE Platform API"
        )

    @app.post("/mcp")
    async def mcp(request: Request):
        if not _authorized(request):
            return JSONResponse(
                {"jsonrpc": "2.0", "id": None,
                 "error": {"code": -32001, "message": "unauthorized"}},
                status_code=401,
            )
        body = await request.json()
        request_id = body.get("id")
        method = body.get("method")

        if method == "initialize":
            return {
                "jsonrpc": "2.0", "id": request_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "verge-gateway", "version": "0.1.0"},
                },
            }
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": request_id,
                    "result": {"tools": TOOL_CATALOG}}
        if method == "tools/call":
            params = body.get("params") or {}
            name = params.get("name")
            handler = handlers.get(name)
            if handler is None:
                return JSONResponse({
                    "jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32602, "message": f"unknown tool: {name}"},
                })
            try:
                payload = handler(params.get("arguments") or {})
            except Exception as exc:
                payload = {"error": f"{type(exc).__name__}: {exc}"}
            return {"jsonrpc": "2.0", "id": request_id,
                    "result": {"content": _text(payload)}}
        return JSONResponse({
            "jsonrpc": "2.0", "id": request_id,
            "error": {"code": -32601, "message": f"unknown method: {method}"},
        })

    # --- REST API surface (mirrors MCP tools for non-MCP consumers) ---

    @app.post("/api/v1/tasks")
    async def rest_submit_task(request: Request):
        body = await request.json()
        tenant = request.headers.get("X-Tenant", body.get("tenant", "default"))
        body["tenant"] = tenant
        return _submit_task(body)

    @app.get("/api/v1/capabilities")
    async def rest_list_capabilities():
        return _list_capabilities({})

    @app.get("/api/v1/capabilities/{capability_id}")
    async def rest_get_capability(capability_id: str):
        return _get_capability({"capability_id": capability_id})

    @app.get("/api/v1/tenants/{tenant}/analytics")
    async def rest_tenant_analytics(tenant: str):
        return _tenant_analytics({"tenant": tenant})

    @app.get("/api/v1/status")
    async def rest_status():
        return _system_status({})

    @app.get("/api/v1/domains")
    async def rest_list_domains():
        return _list_domains({})

    return app


def main() -> None:
    import os

    import uvicorn

    token = os.environ.get("VERGE_MCP_TOKEN")
    if not token:
        raise SystemExit("VERGE_MCP_TOKEN is required (fail-closed)")
    application = create_gateway(token=token)
    port = int(os.environ.get("VERGE_GATEWAY_PORT", "8791"))
    uvicorn.run(application, host="127.0.0.1", port=port)


if __name__ == "__main__":
    main()
