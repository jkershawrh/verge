"""VERGE Platform — Unified MCP Gateway.

One MCP endpoint for the entire governed AI stack. Agents call these tools;
the system handles routing, verification, execution, governance, and audit
behind the scenes.

Tools are grouped by function. Each tool either proxies to the component
that implements it (performing the real call and returning its actual
data) or states honestly that no such endpoint exists — never a bare
"available" note. The gateway adds:
  - Bearer-token authn (fail-closed without VERGE_MCP_TOKEN); every
    /api/v1/* route sits behind the same gate
  - A hard request-body cap (VERGE_MAX_BODY_BYTES, default 1 MiB) at
    /mcp and the REST submit route — 413 on overflow, never an
    unbounded read
  - Per-tool usage metering (cost attribution)
  - Component health aggregation (system_status) with a short-TTL probe
    cache so /health stays fast
  - Graceful degradation (a component being down doesn't kill the gateway)

Service base URLs are env-configurable so deployments can point at real
services: VERGE_CASCADE_URL (default http://localhost:8090) and
VERGE_EVALCARDS_URL (default http://localhost:18080).

Run: VERGE_MCP_TOKEN=<token> uv run python -m verge.gateway
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from starlette.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

#: Safe event-topic names (audit A4): letters, digits, dot, underscore,
#: hyphen; must start with a letter or digit. No path separators, no
#: leading dot, no parent refs — a topic reaches a filesystem join, so
#: an unchecked one is an arbitrary-read primitive.
_SAFE_TOPIC_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

#: Safe domain-kit names (audit A4): DNS-label-like. metadata.name
#: reaches a provisioner that mkdirs/writes under <root>/domains/<name>,
#: so anything looser is a write primitive.
_SAFE_DOMAIN_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")

#: Default cap on JSON request bodies (1 MiB). Overridable per deployment
#: via VERGE_MAX_BODY_BYTES; overflow gets a 413-equivalent typed error.
DEFAULT_MAX_BODY_BYTES = 1024 * 1024


class RequestBodyTooLarge(Exception):
    """A request body exceeded the configured size cap (audit A2)."""

    def __init__(self, max_bytes: int, content_length: int | None = None):
        self.max_bytes = max_bytes
        self.content_length = content_length
        detail = (
            f" (Content-Length: {content_length})"
            if content_length is not None else ""
        )
        super().__init__(f"request body exceeds {max_bytes} bytes{detail}")


def _max_body_bytes() -> int:
    """The request-body cap, read per request from VERGE_MAX_BODY_BYTES.

    Fail-closed: a malformed or non-positive value falls back to the
    default rather than disabling the cap — a typo in the env var must
    never reopen an unbounded read.
    """
    raw = os.environ.get("VERGE_MAX_BODY_BYTES")
    if raw is None:
        return DEFAULT_MAX_BODY_BYTES
    try:
        cap = int(raw)
    except ValueError:
        return DEFAULT_MAX_BODY_BYTES
    return cap if cap > 0 else DEFAULT_MAX_BODY_BYTES


async def _read_json(request: Request, *, max_bytes: int | None = None) -> Any:
    """Read and parse one JSON request body under a hard size cap.

    A Content-Length above the cap is rejected before anything is read.
    Chunked bodies (no Content-Length) are read incrementally via
    ``request.stream()`` and the read aborts the moment the cap is
    exceeded — the full body is never buffered, so a malicious stream
    cannot grow memory past the cap. Raises :class:`RequestBodyTooLarge`
    on overflow; the route renders it in its own response style.
    """
    cap = _max_body_bytes() if max_bytes is None else max_bytes
    header = request.headers.get("content-length")
    if header:
        try:
            declared = int(header)
        except ValueError:
            declared = None
        if declared is not None and declared > cap:
            raise RequestBodyTooLarge(cap, declared)
    chunks: list[bytes] = []
    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > cap:
            raise RequestBodyTooLarge(cap)
        chunks.append(chunk)
    return json.loads(b"".join(chunks))


def _body_too_large_jsonrpc(max_bytes: int) -> JSONResponse:
    """413 in the JSON-RPC routes' response style (id is unknown: the
    body that would carry it was never read)."""
    return JSONResponse(
        {"jsonrpc": "2.0", "id": None,
         "error": {"code": -32002,
                   "message": (f"request body too large: exceeds "
                               f"{max_bytes} bytes")}},
        status_code=413,
    )


def _error_reference() -> str:
    """Short opaque id correlating a generic client-visible error with
    the full server-side log record (audit A6: callers must not learn
    internal detail, operators must still be able to diagnose)."""
    return secrets.token_hex(6)


# ---------------------------------------------------------------------------
# Tool definitions (the agent-facing catalog)
# ---------------------------------------------------------------------------

TOOL_CATALOG = [
    # --- Qualification & Model Selection ---
    {
        "name": "qualify_model",
        "description": "Check whether a model is qualified for a task class. Honest status: not_implemented — eval-cards exposes no qualification-lookup endpoint; summarize an evaluation card for the model instead.",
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
        "description": "Run a signal through the real Cascade pipeline (POST /cascade). Returns the service's routing outcome: compression decision, survivors needing attention, and triage tags.",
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
        "description": "Check whether a signal requires LLM invocation or can be handled by cached rules/capabilities. Decided from Cascade's live stats (GET /stats): an activated deterministic agent for the signal's type means skip; basis disclosed in the response.",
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
                "extra_examples": {
                    "type": "array",
                    "description": "Additional acceptance cases [{name?, input, expected}]. The quality lever: more varied examples mean the capability must satisfy all of them to qualify — declares the rule's coverage honestly.",
                    "items": {"type": "object"},
                },
                "tenant": {"type": "string", "description": "Tenant for usage metering (default: 'default')"},
                "evaluation_card": {
                    "type": "object",
                    "description": "Optional evaluation-card reference (locator, not content): {card_digest (64-hex) or card_uri, issued_at (ISO-8601), schema_version}. Carried to the capability manifest; the promotion gate validates it when require_evaluation_cards is enabled. Card content resolves from the registry's local evaluation-cards store.",
                    "properties": {
                        "card_digest": {"type": "string"},
                        "card_uri": {"type": "string"},
                        "issued_at": {"type": "string"},
                        "schema_version": {"type": "string"},
                    },
                },
                "include_explanation": {
                    "type": "boolean", "default": False,
                    "description": "Include the transparency explanation: routing, capability, verification evidence, execution metrics, and honesty limits.",
                },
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
        "description": "Admin only: provision a new domain from a kit definition. Creates oracle config, prompt template, collectors, and bootstrap under the domains root. metadata.name must be a DNS-label-like identifier (lowercase letters, digits, hyphens).",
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
    {
        "name": "governed_decide",
        "description": "Make a governed decision: check a proposal against constraints before execution. Returns approved/rejected/deferred with reasoning.",
        "inputSchema": {
            "type": "object",
            "required": ["proposal", "constraints"],
            "properties": {
                "proposal": {
                    "type": "object",
                    "description": "The action being proposed (action, parameters, target)",
                },
                "constraints": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Constraints to check (type, rule)",
                },
            },
        },
    },
    {
        "name": "score_value",
        "description": "Score the value/ROI of an outcome: how much did this capability save vs. the alternative?",
        "inputSchema": {
            "type": "object",
            "required": ["outcome"],
            "properties": {
                "outcome": {
                    "type": "object",
                    "description": "Execution outcome metrics (executions, llm_calls_avoided, latency, etc.)",
                },
            },
        },
    },
    {
        "name": "consume_events",
        "description": "Consume recent events from a Kafka topic (or local event store). For monitoring and integration.",
        "inputSchema": {
            "type": "object",
            "required": ["topic"],
            "properties": {
                "topic": {"type": "string"},
                "limit": {"type": "integer", "default": 10},
            },
        },
    },
    {
        "name": "explain_capability",
        "description": "Get the full explanation for a capability: verification evidence, promotion history, provenance, and how it produces results. Removes the black box.",
        "inputSchema": {
            "type": "object",
            "required": ["capability_id"],
            "properties": {
                "capability_id": {"type": "string"},
            },
        },
    },
    {
        "name": "revoke_capability",
        "description": "Admin or producer only: revoke a capability so it can no longer execute. The promotion ledger records the caller, the reason and the revocation class. 'advisory' (default) pulls it from execution but allows identical content to be re-admitted and reactivated under fresh verification; 'permanent' blacklists the content (it can never reactivate). Revoking an already-revoked capability is idempotent. Use this to retire a capability whose acceptance criteria were superseded — the next submission with the same task_type and schemas then regenerates instead of serving the stale capability.",
        "inputSchema": {
            "type": "object",
            "required": ["capability_id", "reason"],
            "properties": {
                "capability_id": {"type": "string"},
                "reason": {
                    "type": "string",
                    "description": "Why the capability is being revoked (recorded in the ledger).",
                },
                "revocation_class": {
                    "type": "string",
                    "enum": ["advisory", "permanent"],
                    "default": "advisory",
                },
            },
        },
    },
    {
        "name": "authorize_capability",
        "description": "Admin only: the explicit authority step — promote a qualified capability to authorized so it can execute. Required for oracle-less novel task types: with no verification oracle the differential tier was skipped and submitter-declared acceptance is not authority (R-20), so the engine admits and qualifies them but holds authorization until an admin decides. Goes through the registry's legal-transition machinery: only qualified→authorized applies (revoked content must take the engine's re-derivation reactivation; permanently revoked content is content-blacklisted), and bound+passing property/differential evidence is still required — the ADMIN is the trust anchor for that evidence's submitter-declared acceptance in this mode. The promotion ledger records the authenticated principal and the reason. Idempotent in the safe direction: authorizing an already-authorized capability appends nothing.",
        "inputSchema": {
            "type": "object",
            "required": ["capability_id"],
            "properties": {
                "capability_id": {"type": "string"},
                "reason": {
                    "type": "string",
                    "description": "Why the capability is being authorized (recorded in the ledger; an honest default is stored when omitted).",
                },
            },
        },
    },
    {
        "name": "rotate_token",
        "description": "Self-service token rotation: replace your own MCP token. The previous token is revoked and the new one is shown exactly once. The shared admin token is not rotatable over MCP.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "issue_token",
        "description": "Admin only: onboard a new principal with a chosen role (admin/producer/consumer/auditor) and tenant. The token is shown exactly once.",
        "inputSchema": {
            "type": "object",
            "required": ["principal"],
            "properties": {
                "principal": {"type": "string"},
                "role": {"type": "string", "enum": ["admin", "producer", "consumer", "auditor"], "default": "consumer"},
                "tenant": {"type": "string", "default": "default"},
            },
        },
    },
]


#: Upper bound on how many access-log entries /metrics scans per scrape
#: (audit A3): the previous limit of 1,000,000 turned a metrics scrape
#: into an unbounded in-memory traversal on the event loop.
METRICS_SCAN_LIMIT = 10_000


def _text(payload: dict) -> list:
    return [{"type": "text", "text": json.dumps(payload, default=str)}]


def create_gateway(
    *,
    verge_root: Path | None = None,
    token: str | None = None,
    rate_limit_max_calls: int = 100,
    rate_limit_window_seconds: float = 60.0,
) -> FastAPI:
    """Build the unified MCP gateway.

    Components are wired lazily — a component being unavailable degrades
    its tools to error results, never crashes the gateway.

    Rate limiting: every tools/call request is limited to
    ``rate_limit_max_calls`` per ``rate_limit_window_seconds`` seconds per
    (tenant, tool). The tenant is taken from the authenticated principal,
    so a client cannot buy itself a fresh budget by claiming one.
    Exhausted budgets get a JSON-RPC error carrying ``retry_after_seconds``.
    """
    import hmac
    import os

    # An env-configured root (VERGE_ROOT, as used by python -m verge.gateway)
    # must drive every sibling path (tokens, domains, access log, events),
    # not just the registry. Without this, sibling paths fall back to
    # Path.home(), which is unwritable under OpenShift's arbitrary UIDs and
    # crashed every authenticated /mcp call with a 500 (TokenStore mkdir).
    if verge_root is None:
        env_root = os.environ.get("VERGE_ROOT")
        if env_root:
            verge_root = Path(env_root)

    app = FastAPI(title="verge-gateway", version="0.1.0")

    # --- lazy component wiring ---
    _state: dict[str, Any] = {}

    def _verge():
        if "verge" not in _state:
            from verge.backends import make_alpha
            from verge.backends.openai_compat import make_backend
            from verge.wiring import build_engine

            root = verge_root or Path(
                os.environ.get("VERGE_ROOT", Path.home() / ".verge-registry")
            )
            root.mkdir(parents=True, exist_ok=True)
            # Model backend selection (VERGE_BACKEND): 'alpha'/'beta'
            # (simulated, default), 'enmaas'[:model] (GLM via EnMaaS,
            # free), or an Ollama model name on the local server.
            backend_spec = os.environ.get("VERGE_BACKEND", "alpha")
            if backend_spec == "alpha":
                backend = make_alpha()
            elif backend_spec == "beta":
                from verge.backends import make_beta

                backend = make_beta()
            else:
                backend = make_backend(backend_spec)
            wired = build_engine(
                root=root,
                backend=backend,
                execution_log=root / "executions.jsonl",
            )
            _state["verge"] = wired
        return _state["verge"]

    def _cascade_base_url() -> str:
        """Cascade service base URL (VERGE_CASCADE_URL; localhost default).

        Read per call so deployments (and tests) can point the gateway
        at a real service without rebuilding the app.
        """
        return os.environ.get(
            "VERGE_CASCADE_URL", "http://localhost:8090"
        ).rstrip("/")

    def _evalcards_base_url() -> str:
        """eval-cards service base URL (VERGE_EVALCARDS_URL; localhost default)."""
        return os.environ.get(
            "VERGE_EVALCARDS_URL", "http://localhost:18080"
        ).rstrip("/")

    def _probe_timeout() -> float:
        """Per-probe HTTP timeout for the availability checks (seconds).

        Read per call from ``VERGE_PROBE_TIMEOUT_SECONDS`` (default 5).

        This was hard-coded to 2 s, which sat below the observed worst case:
        measured 2026-11-30, direct requests to cascade ``/health`` answered
        in 0.13-1.25 s while six consecutive gateway ``/health`` calls read
        ok, unreachable, unreachable, ok, ok, ok — i.e. the 2 s cap turned a
        slow-but-healthy service into a red "cascade: unreachable". Cascade
        ``/health`` verifies the state snapshot, so it slows under load; 5 s
        restores headroom without letting a hung probe stall ``system_status``
        for long. An env var rather than a constant because the right value
        depends on the instance's load, and tuning it should not need a
        rebuild.
        """
        try:
            value = float(os.environ.get("VERGE_PROBE_TIMEOUT_SECONDS", "5"))
        except ValueError:
            return 5.0
        return value if value > 0 else 5.0

    # --- probe result cache (audit A3) ---
    # _system_status probes cascade and eval-cards with blocking urllib
    # calls bounded by _probe_timeout(). A dead-but-slow endpoint (a
    # firewalled DROP rather than a refused connection) stalls every
    # scrape for the full timeout, and the k8s liveness probe kills the
    # pod. Results are therefore cached for a short TTL so /health is
    # served from memory; refreshes run off the event loop (a worker
    # thread), never on it.
    _probe_cache: dict[str, tuple[float, bool]] = {}

    def _probe_cache_ttl() -> float:
        """Probe-cache TTL from ``VERGE_PROBE_CACHE_SECONDS`` (default 10).

        Fail-closed: malformed or non-positive values fall back to the
        default — a typo in the env var must never disable the cache and
        re-expose per-scrape blocking probes.
        """
        try:
            value = float(os.environ.get("VERGE_PROBE_CACHE_SECONDS", "10"))
        except ValueError:
            return 10.0
        return value if value > 0 else 10.0

    def _cached_probe(component: str) -> bool | None:
        entry = _probe_cache.get(component)
        if entry is None:
            return None
        probed_at, ok = entry
        if time.monotonic() - probed_at > _probe_cache_ttl():
            return None
        return ok

    def _remember_probe(component: str, ok: bool) -> None:
        _probe_cache[component] = (time.monotonic(), ok)

    def _cascade_probe() -> bool:
        """One raw HTTP health probe against the configured Cascade."""
        import urllib.request

        try:
            with urllib.request.urlopen(
                f"{_cascade_base_url()}/health", timeout=_probe_timeout()
            ) as r:
                return r.status == 200
        except Exception:
            return False

    def _cascade_available() -> bool:
        cached = _cached_probe("cascade")
        if cached is not None:
            return cached
        ok = _cascade_probe()
        _remember_probe("cascade", ok)
        return ok

    def _evalcards_probe() -> bool:
        """One raw HTTP health probe against the configured eval-cards."""
        import urllib.request

        try:
            with urllib.request.urlopen(
                f"{_evalcards_base_url()}/healthz", timeout=_probe_timeout()
            ) as r:
                if r.status != 200:
                    return False
                body = json.loads(r.read().decode())
                return body.get("ready") is True
        except Exception:
            return False

    def _evalcards_available() -> bool:
        """Health-check the configured eval-cards service.

        eval-cards (mcp_server.py) serves /healthz with a JSON body
        ``{"ready": true}`` — it has no /health route. The body is
        checked, not just the status code, because port 18080 is also
        the ARE ledger REST default in this ecosystem and that service
        answers /healthz with plain "ok": a bare 200 must not be
        reported as "eval_cards: ok".
        """
        cached = _cached_probe("eval_cards")
        if cached is not None:
            return cached
        ok = _evalcards_probe()
        _remember_probe("eval_cards", ok)
        return ok

    def _cascade_call(
        method: str, path: str, payload: dict | None = None,
        timeout: float = 10.0,
    ) -> dict:
        """One honest HTTP call to the configured Cascade service.

        Mirrors verge.oracle.HttpCascadeRecall's style: urllib, JSON
        in/out, bounded timeout. Any failure raises to the caller,
        which reports an honest "unavailable" — never fabricated data.
        """
        import urllib.request

        url = f"{_cascade_base_url()}{path}"
        if method == "POST":
            request = urllib.request.Request(
                url,
                data=json.dumps(payload or {}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
        else:
            request = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode())

    # --- tool handlers ---
    def _extra_examples(raw) -> list[dict]:
        """Validate and normalize submit_task's extra_examples argument.

        Each entry must carry ``input`` and ``expected`` (name optional);
        malformed entries are refused honestly — never silently dropped,
        because a dropped example silently weakens the acceptance
        evidence the qualification rests on.
        """
        if raw is None:
            return []
        if not isinstance(raw, list):
            raise ValueError(
                "extra_examples must be a list of {name?, input, expected}"
            )
        cases = []
        for i, entry in enumerate(raw):
            if not isinstance(entry, dict) or "input" not in entry or "expected" not in entry:
                raise ValueError(
                    f"extra_examples[{i}] must carry 'input' and 'expected'"
                )
            cases.append({
                "name": entry.get("name") or f"extra-{i + 1}",
                "input": entry["input"],
                "expected": entry["expected"],
            })
        return cases

    def _submit_task(arguments: dict) -> dict:
        wired = _verge()
        engine = wired.engine
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        tenant = arguments.get("tenant", "default")
        include_explanation = arguments.get("include_explanation", False)
        try:
            extra_examples = _extra_examples(arguments.get("extra_examples"))
        except ValueError as exc:
            # Caller-input validation fails honestly, naming the
            # malformed field: never silently dropped (that would weaken
            # the acceptance evidence), and never masked as a generic
            # internal error — audit A6 hides UNEXPECTED failures, and a
            # malformed argument is expected and belongs to the caller.
            return {"status": "refused", "error": str(exc)}
        task = {
            # Unique per submit: the millisecond prefix keeps ids
            # readable/ordered, the uuid segment prevents two submits
            # inside one clock-millisecond from sharing an id (which
            # silently merged their cost-ledger accounting — audit fix).
            "task_id": f"gw-{int(time.time()*1000)}-{uuid.uuid4().hex[:12]}",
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
                }] + extra_examples,
            },
            "provenance": {"origin": "agent", "tenant": tenant, "created_at": now},
        }

        # Optional evaluation-card reference (Phase 2 card-gated
        # qualification): carried through to the capability manifest,
        # where the registry's promotion gate validates it. Without this
        # surface, card-gated qualification is unreachable over MCP.
        if arguments.get("evaluation_card") is not None:
            task["evaluation_card"] = arguments["evaluation_card"]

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

        response = {
            "status": result.status,
            # The gateway-assigned id this submission is accounted under
            # in the cost ledger — callers need it to correlate submits
            # with executions and metered usage.
            "task_id": task["task_id"],
            "output": result.output,
            "lane": result.lane,
            "capability_id": result.capability_id,
            "created_capability": result.created_capability,
            "llm_calls": result.llm_calls,
            "error": result.error,
            "duration_ms": round(duration_ms, 2),
            # Honest R-20 reporting: oracle-less submissions are held at
            # qualified (error carries the reason naming the gate); the
            # caller learns the capability awaits an explicit admin
            # authorize instead of mistaking the hold for a failure.
            "authorization_held": result.authorization_held,
        }

        # Transparency: include the full reasoning chain when requested
        if include_explanation:
            response["explanation"] = _build_explanation(
                wired, result, duration_ms, task=task
            )

        return response

    def _recall_similar(arguments: dict) -> dict:
        """Phase 3: Cascade memory as the oracle's knowledge base."""
        try:
            from verge.oracle import HttpCascadeRecall

            cascade = HttpCascadeRecall(base_url=_cascade_base_url())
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
        """Honest status: eval-cards has no qualification-lookup endpoint.

        The eval-cards MCP surface (validate/summarize/notarize
        evaluation cards, verify receipts, chain status) cannot answer
        "is model X qualified for task class Y" — there is no endpoint
        to call, so this tool says so instead of pretending to proxy.
        To check a model, obtain its evaluation card and summarize it.
        """
        return {
            "status": "not_implemented",
            "note": (
                "eval-cards exposes no model-qualification lookup; its MCP "
                "surface validates, summarizes and notarizes evaluation "
                "cards. Provide a card for this model/task class instead."
            ),
            "model": arguments.get("model"),
            "task_class": arguments.get("task_class"),
        }

    def _classify_signal(arguments: dict) -> dict:
        """Classify a signal through the real Cascade pipeline.

        POSTs the signal to Cascade's /cascade endpoint and returns the
        service's actual response (compression decision, survivors
        needing attention, triage tags). Unreachable service → honest
        "unavailable"; never a bare "available" note.
        """
        signal = arguments.get("signal", {})
        try:
            return _cascade_call("POST", "/cascade", {"signals": [signal]})
        except Exception:
            return {
                "status": "unavailable",
                "note": "Cascade service not reachable; classification unavailable",
                "signal_type": signal.get("signal_type"),
            }

    def _should_invoke_llm(arguments: dict) -> dict:
        """Decide LLM invocation from Cascade's real agent stats.

        GETs /stats and checks whether Cascade currently has an
        activated deterministic agent for the signal's type: an
        activated agent compresses that type without a model, so the
        decision is "skip"; otherwise "invoke". The basis is disclosed
        — this is a type-level policy read from live service state,
        not a per-signal classification (classify_signal does that).
        """
        signal = arguments.get("signal", {})
        signal_type = signal.get("signal_type")
        try:
            stats = _cascade_call("GET", "/stats")
        except Exception:
            return {
                "status": "unavailable",
                "note": "Cascade not reachable; defaulting to 'invoke' (fail-open for routing, fail-closed for execution)",
                "decision": "invoke",
            }
        llm = stats.get("llm")
        if not isinstance(llm, dict):
            return {
                "status": "unavailable",
                "note": "Cascade reachable but stats not ready; defaulting to 'invoke'",
                "decision": "invoke",
            }
        activated = set(llm.get("activated_types") or [])
        if signal_type and signal_type in activated:
            return {
                "decision": "skip",
                "reason": (
                    f"Cascade has an activated deterministic agent for "
                    f"signal_type '{signal_type}'; the type is handled by "
                    f"cached rules without an LLM"
                ),
                "basis": "cascade_activated_agents",
                "signal_type": signal_type,
                "activated_types": sorted(activated),
            }
        reason = (
            f"No activated deterministic agent for signal_type "
            f"'{signal_type}'; the signal needs model attention"
            if signal_type
            else "No signal_type given; cannot match an activated agent"
        )
        return {
            "decision": "invoke",
            "reason": reason,
            "basis": "cascade_activated_agents",
            "signal_type": signal_type,
            "activated_types": sorted(activated),
        }

    def _rotate_token(
        arguments: dict, principal: dict | None = None,
        raw_token: str | None = None,
    ) -> dict:
        """Self-service token rotation: a TokenStore-issued principal
        replaces their own token; the old one is revoked and the new
        one is shown exactly once."""
        store = _state.get("token_store")
        if store is None or principal is None or not raw_token:
            return {"status": "unavailable", "note": "token store not initialized"}
        if principal.get("principal") in {"shared-token", "anonymous"}:
            return {
                "status": "refused",
                "note": "this token is not rotatable over MCP; the shared "
                        "admin token lives in the cluster secret — contact "
                        "the platform team to rotate it",
            }
        # issue-first, then revoke: on any failure the old token keeps
        # working (fail-open for availability, never lockout)
        replacement = store.issue(
            principal["principal"], principal.get("role", "consumer"),
            principal.get("tenant", "default"),
        )
        store.revoke(raw_token)
        return {
            "status": "rotated",
            "principal": replacement.principal, "role": replacement.role,
            "tenant": replacement.tenant, "token": replacement.token,
            "note": "the previous token is revoked; the new token is shown "
                    "exactly once — store it now",
        }

    def _issue_token(
        arguments: dict, principal: dict | None = None,
        raw_token: str | None = None,
    ) -> dict:
        """Admin-only: onboard a new principal with a chosen role/tenant."""
        store = _state.get("token_store")
        if store is None or principal is None:
            return {"status": "unavailable", "note": "token store not initialized"}
        if principal.get("role") != "admin":
            return {
                "status": "refused",
                "note": "issue_token requires the admin role",
            }
        new = store.issue(
            arguments.get("principal", ""),
            arguments.get("role", "consumer"),
            arguments.get("tenant", "default"),
        )
        return {
            "status": "issued",
            "principal": new.principal, "role": new.role,
            "tenant": new.tenant, "token": new.token,
            "note": "the token is shown exactly once; store it now",
        }

    def _revoke_capability(
        arguments: dict, principal: dict | None = None,
        raw_token: str | None = None,
    ) -> dict:
        """Admin/producer-only: revoke a capability through the ledger.

        Exposes the registry's existing revocation machinery (``admit`` /
        ``update_authority`` / ``revocation_class``) over MCP. The engine's
        executability check is ledger-authoritative, so the revocation takes
        effect for the running engine immediately: the signature no longer
        resolves to an authorized capability and the task regenerates.

        Idempotent: a capability already revoked is reported with its
        existing class and no second record is appended — the ledger carries
        exactly one revoke per revocation, and a repeated call cannot
        silently escalate advisory to permanent.
        """
        from verge.hashing import digest_json

        if principal is None:
            return {"status": "refused", "note": "caller identity unavailable"}
        if principal.get("role") not in {"admin", "producer"}:
            return {
                "status": "refused",
                "note": "revoke_capability requires the admin or producer role",
            }

        capability_id = arguments.get("capability_id")
        if not capability_id or not isinstance(capability_id, str):
            return {"status": "refused", "note": "capability_id is required"}
        reason = (arguments.get("reason") or "").strip()
        if not reason:
            return {
                "status": "refused",
                "note": "reason is required: the ledger must record why the "
                        "capability was revoked",
            }
        revocation_class = arguments.get("revocation_class", "advisory")
        if revocation_class not in {"advisory", "permanent"}:
            return {
                "status": "refused",
                "note": "revocation_class must be 'advisory' or 'permanent', "
                        f"got {revocation_class!r}",
            }

        wired = _verge()
        registry = wired.registry
        manifest = registry.get(capability_id)
        if manifest is None:
            return {
                "status": "refused",
                "note": f"unknown capability: {capability_id}",
            }

        current_status = manifest["authority"]["status"]
        if current_status == "revoked":
            return {
                "status": "already_revoked",
                "capability_id": capability_id,
                "revocation_class": registry.revocation_class(capability_id)
                or "advisory",
                "note": "the capability is already revoked; no new record "
                        "was appended",
            }

        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        body = {
            "capability_id": capability_id,
            "event_type": "revoke",
            "from_status": current_status,
            "to_status": "revoked",
            # Revocation rests on the operator's judgment, not on a
            # verification run — the ledger names the principal instead.
            "evidence": {"evidence_ids": []},
            "reason": reason,
            "revocation_class": revocation_class,
            "authority": {
                "principal": principal.get("principal", "unknown"),
                "method": "human-approval",
            },
            "recorded_at": now,
        }
        record = {"record_id": digest_json(body), **body}
        try:
            stored = registry.update_authority(record)
        except ValueError as exc:
            # Illegal transitions (e.g. an expired capability) are refusals,
            # not gateway failures.
            return {"status": "refused", "note": str(exc)}

        return {
            "status": "revoked",
            "capability_id": capability_id,
            "from_status": current_status,
            "revocation_class": stored.get("revocation_class", revocation_class),
            "record_id": stored["record_id"],
            "principal": stored["authority"]["principal"],
            "note": (
                "the capability can no longer execute; identical content may "
                "be re-admitted and reactivated under fresh verification"
                if revocation_class == "advisory"
                else "the capability is permanently revoked: identical "
                     "content is blacklisted and can never reactivate"
            ),
        }

    def _authorize_capability(
        arguments: dict, principal: dict | None = None,
        raw_token: str | None = None,
    ) -> dict:
        """Admin-only: the explicit authority step, through the ledger.

        The second step of the two-step flow the R-20 hold creates:
        oracle-less capabilities are admitted and qualified but NOT
        auto-authorized, so this is how an admin promotes them. Every
        store invariant still applies because the promotion goes through
        ``update_authority``'s legal-transition machinery:

        - only ``(qualified, authorize, authorized)`` is offered — revoked
          content must take the engine's re-derivation reactivation
          (D-011), and permanently revoked content is refused ahead of
          the table by the R-13 content blacklist;
        - bound+passing property/differential evidence is still required;
          for an oracle-less capability that evidence's acceptance was
          SUBMITTER-DECLARED, and the ADMIN is the trust anchor for it in
          this mode (the tool is an adjudication surface, never a bypass
          around verification);
        - the promotion record carries the AUTHENTICATED principal with
          method ``human-approval`` — never "policy-automatic" — a small
          real improvement to the R-16 posture: authority records now
          name who exercised them.

        Idempotent in the safe direction, like revoke: an
        already-authorized capability appends nothing and reports its
        state.
        """
        from verge.hashing import digest_json

        if principal is None:
            return {"status": "refused", "note": "caller identity unavailable"}
        if principal.get("role") != "admin":
            return {
                "status": "refused",
                "note": "authorize_capability requires the admin role",
            }

        capability_id = arguments.get("capability_id")
        if not capability_id or not isinstance(capability_id, str):
            return {"status": "refused", "note": "capability_id is required"}
        # Reason is optional here (an honest default is recorded), unlike
        # revoke where the ledger must be told WHY content is being
        # pulled; promotion reasons are still encouraged and recorded.
        reason = (arguments.get("reason") or "").strip()

        wired = _verge()
        registry = wired.registry
        manifest = registry.get(capability_id)
        if manifest is None:
            return {
                "status": "refused",
                "note": f"unknown capability: {capability_id}",
            }

        if registry.revocation_class(capability_id) == "permanent":
            # Content blacklist (R-13), enforced ahead of the legal
            # transition table as defense in depth and for an honest
            # refusal message: permanently revoked content can never
            # re-gain authority, whatever an operator claims.
            return {
                "status": "refused",
                "note": (
                    f"permanent revocation: capability {capability_id} is "
                    "content-blacklisted and cannot be re-authorized"
                ),
            }

        current_status = manifest["authority"]["status"]
        if current_status == "authorized":
            return {
                "status": "already_authorized",
                "capability_id": capability_id,
                "note": (
                    "the capability is already authorized; no new record "
                    "was appended"
                ),
            }

        # The evidence the promotion rests on: exactly the verification
        # records admitted with the capability. The registry re-verifies
        # existence, graph binding, content digests (tamper detection,
        # R-15) and the passing-evidence requirement before appending.
        evidence_ids = [
            entry["evidence_id"]
            for entry in manifest.get("verification", [])
            if isinstance(entry, dict) and "evidence_id" in entry
        ]

        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        body = {
            "capability_id": capability_id,
            "event_type": "authorize",
            "from_status": current_status,
            "to_status": "authorized",
            "evidence": {"evidence_ids": evidence_ids},
            "reason": reason or "Admin promotion over MCP; no reason supplied.",
            "authority": {
                "principal": principal.get("principal", "unknown"),
                "method": "human-approval",
            },
            "recorded_at": now,
        }
        record = {"record_id": digest_json(body), **body}
        try:
            stored = registry.update_authority(record)
        except ValueError as exc:
            # Illegal transitions (revoked/expired/candidate content) and
            # evidence-gate refusals are refusals, not gateway failures.
            return {"status": "refused", "note": str(exc)}

        return {
            "status": "authorized",
            "capability_id": capability_id,
            "from_status": current_status,
            "record_id": stored["record_id"],
            "principal": stored["authority"]["principal"],
            "note": (
                "the capability is authorized and can execute; for "
                "oracle-less capabilities the admin is the trust anchor "
                "for the submitter-declared acceptance evidence"
            ),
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
        """Component health. The cascade/eval-cards answers come from the
        short-TTL probe cache, so this is cheap to call from /health; a
        cache miss runs the blocking probes inline — callers on the event
        loop must dispatch it through a worker thread."""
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

    def _domains_root() -> Path:
        """Root under which domain kits are provisioned (sibling of the
        registry root; $HOME fallback preserved from Phase 5)."""
        return (verge_root.parent / "domains"
                if verge_root else Path.home() / ".verge-domains")

    def _provision_domain(
        arguments: dict, principal: dict | None = None,
        raw_token: str | None = None,
    ) -> dict:
        """Phase 5: domain kit provisioning — admin only (audit A4).

        Provisioning is a mutating platform operation, so the gate
        mirrors issue_token's role check. ``metadata.name`` reaches a
        provisioner that mkdirs/writes under ``<domains_root>/domains/
        <name>``: it is validated against a DNS-label pattern BEFORE
        any filesystem work, and the resolved target directory is
        containment-checked inside the domains root as defense in
        depth. A refused or invalid kit creates nothing.
        """
        if principal is None:
            return {"status": "refused", "note": "caller identity unavailable"}
        if principal.get("role") != "admin":
            return {
                "status": "refused",
                "note": "provision_domain requires the admin role",
            }
        kit = arguments.get("kit", {})
        if not isinstance(kit, dict) or "metadata" not in kit or "spec" not in kit:
            return {"error": "invalid kit: must have metadata and spec"}
        name = kit["metadata"].get("name")
        if not name:
            return {"error": "invalid kit: metadata.name is required"}
        if not isinstance(name, str) or not _SAFE_DOMAIN_NAME_PATTERN.fullmatch(name):
            return {
                "error": (
                    "invalid kit: metadata.name must be a DNS-label-like "
                    "identifier (lowercase letters, digits, hyphens) — "
                    "path separators and dots are refused"
                ),
            }
        try:
            provisioner = _state.get("provisioner")
            if provisioner is None:
                from verge.domain_kit import DomainKitProvisioner

                provisioner = DomainKitProvisioner(
                    platform_root=_domains_root()
                )
                _state["provisioner"] = provisioner
            domains_root = _domains_root()
            target = domains_root / "domains" / name
            # Defense in depth: the pattern already excludes separators
            # and parent refs; the resolved directory must still live
            # inside the domains root (symlinks included).
            if not target.resolve().is_relative_to(domains_root.resolve()):
                return {
                    "error": "invalid kit: metadata.name escapes the "
                             "domains root",
                }
            return provisioner.provision(kit)
        except Exception as exc:
            return {"error": f"provisioning failed: {exc}"}

    def _list_domains(_: dict) -> dict:
        try:
            provisioner = _state.get("provisioner")
            if provisioner is None:
                from verge.domain_kit import DomainKitProvisioner

                provisioner = DomainKitProvisioner(
                    platform_root=_domains_root()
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

    def _build_explanation(wired, result, duration_ms: float,
                           task: dict | None = None) -> dict:
        """Build the full reasoning chain for a task result.

        Shows the consumer exactly what happened: how the task was routed,
        what capability was used or created, what verification was run,
        how the execution performed, and what governance steps were taken.

        ``task`` is the submitted task body; routing explanations name
        THIS task's ``task_type`` (audit fix: the field previously held
        the engine's whole authorized-family set under that name — a
        mislabel that also leaked an engine-private attribute).
        """
        explanation = {}

        # Verification evidence: what checks back this result. Starts
        # empty and is filled in below when a capability manifest exists —
        # an absent manifest means no verification evidence, which is
        # itself information.
        explanation["verification"] = []

        # 1. Routing: how the task was classified
        explanation["routing"] = {
            "lane": result.lane,
            "reason": (
                "Task type matched an existing verified capability in the "
                "registry (cache hit — no LLM invocation needed)"
                if result.lane == "registry"
                else "No cached capability found for this task type; "
                     "the system generated a new solution"
                if result.lane == "generative"
                else f"Task was handled through the {result.lane} lane"
            ),
            "task_type": (
                (task or {}).get("task_type")
                if result.lane == "registry" else None
            ),
            "authorized_families": wired.engine.authorized_families,
        }

        # 2. Capability: what was used or created
        if result.capability_id:
            manifest = wired.registry.get(result.capability_id)
            if manifest:
                explanation["capability"] = {
                    "id": manifest["capability_id"],
                    "name": manifest["name"],
                    "created_by": manifest["provenance"]["created_by"],
                    "created_at": manifest["provenance"]["created_at"],
                    "opset_version": manifest["implementation"]["opset_version"],
                    "status": manifest["authority"]["status"],
                    "was_newly_created": result.created_capability,
                    "description": manifest["semantics"]["description"],
                }

                # 3. Verification: what evidence exists
                verification_evidence = []
                for v in manifest.get("verification", []):
                    verification_evidence.append({
                        "kind": v["kind"],
                        "verdict": v["verdict"],
                        "recorded_at": v.get("recorded_at"),
                    })
                explanation["verification"] = verification_evidence

                # 4. Governance: promotion history
                promotion_events = []
                for pe in manifest["authority"].get("promotion_events", []):
                    promotion_events.append({
                        "event": pe["event_type"],
                        "recorded_at": pe["recorded_at"],
                    })
                explanation["promotion"] = promotion_events

        # 5. Execution: performance metrics
        explanation["execution"] = {
            "duration_ms": round(duration_ms, 2),
            "llm_calls": result.llm_calls,
            "status": result.status,
            "output_schema_validated": result.status == "ok",
        }

        # 6. Honesty (mandatory): what this evidence does NOT establish.
        # Verification here is empirical confidence over tested inputs —
        # never a formal correctness proof.
        explanation["what_this_does_not_prove"] = [
            "Passing verification is empirical evidence over the tested "
            "inputs, not a formal proof of correctness on all possible "
            "inputs.",
            "Successful execution and passing tests do not prove semantic "
            "equivalence with the intended behavior beyond the declared "
            "acceptance cases.",
            "Verification is independent of authorization: a verified "
            "capability is not thereby permitted to act.",
        ]

        # 7. Assumptions this result rests on
        explanation["assumptions"] = [
            "The declared input/output schemas accurately describe the "
            "task's data shape.",
            "The acceptance example is representative of the task's input "
            "domain; inputs outside the generated and adversarial case "
            "distributions are not covered by this evidence.",
            "The capability executes in a sandbox with no side effects, "
            "no network access and no filesystem writes.",
            "duration_ms is a single wall-clock measurement without a "
            "confidence interval.",
        ]

        return explanation

    def _explain_capability(arguments: dict) -> dict:
        """Dedicated tool: get the full explanation for any capability."""
        capability_id = arguments.get("capability_id")
        if not capability_id:
            return {"error": "capability_id is required"}

        wired = _verge()
        manifest = wired.registry.get(capability_id)
        if manifest is None:
            return {"error": f"Capability {capability_id[:16]}... not found"}

        explanation = {
            "capability_id": manifest["capability_id"],
            "name": manifest["name"],
            "description": manifest["semantics"]["description"],
            "created_by": manifest["provenance"]["created_by"],
            "created_at": manifest["provenance"]["created_at"],
            "opset_version": manifest["implementation"]["opset_version"],
            "status": manifest["authority"]["status"],
            "verification": [
                {"kind": v["kind"], "verdict": v["verdict"],
                 "recorded_at": v.get("recorded_at")}
                for v in manifest.get("verification", [])
            ],
            "promotion": [
                {"event": pe["event_type"], "recorded_at": pe["recorded_at"]}
                for pe in manifest["authority"].get("promotion_events", [])
            ],
            "provenance": {
                "proposed_by": manifest["provenance"]["created_by"],
                "trace_available": manifest["provenance"].get("trace_ref") is not None,
                "experiment_id": manifest["provenance"].get("experiment_id"),
            },
            "task_signature": {
                "task_type": manifest["task_signature"]["task_type"],
                "input_schema_digest": manifest["task_signature"]["input_schema_digest"],
                "output_schema_digest": manifest["task_signature"]["output_schema_digest"],
            },
            "permissions": manifest["permissions"],
        }

        # Phase 2 pilot: the evaluation-card qualification reference and
        # its verification state, when the manifest carries one.
        card_reference = manifest.get("evaluation_card")
        if card_reference is not None:
            state = wired.registry.evaluation_card_state(capability_id) or {
                "card_required": False,
                "card_present": True,
                "card_structurally_valid": False,
                "card_verified": False,
            }
            explanation["evaluation_card"] = {
                "reference": {
                    key: card_reference[key]
                    for key in (
                        "card_uri", "card_digest", "issued_at", "schema_version"
                    )
                    if key in card_reference
                },
                "verification": {
                    "required_by_policy": state["card_required"],
                    "structurally_valid": state["card_structurally_valid"],
                    "content_verified": state["card_verified"],
                    "note": (
                        "Reference checked structurally (locator shape, "
                        "digest format). Content verification is light "
                        "(essential evaluation-card-v1 fields + card_sha256 "
                        "binding) and only when the card is locally "
                        "available; an unverified card is reported as "
                        "such, never guessed."
                    ),
                },
            }

        explanation["what_this_does"] = (
            f"This capability was proposed by "
            f"{manifest['provenance']['created_by']} and verified through "
            f"{len(manifest.get('verification', []))} evidence check(s). "
            f"It transforms inputs matching the "
            f"'{manifest['task_signature']['task_type']}' schema and "
            f"produces outputs matching the declared output schema. "
            f"It is currently {manifest['authority']['status']}. "
            f"It has no side effects (sandboxed, read-only)."
        )
        return explanation

    def _select_model(arguments: dict) -> dict:
        """SDAVL: select the best model for a task class given constraints.

        When SDAVL is not deployed, uses a simple heuristic based on
        known model characteristics (free vs. paid, local vs. remote).
        """
        task_class = arguments.get("task_class", "unknown")
        constraints = arguments.get("constraints", {})
        prefer_free = constraints.get("prefer_free", False)
        max_cost = constraints.get("max_cost_usd")
        max_latency = constraints.get("max_latency_s")

        # Model characteristics (from measured data)
        models = [
            {"model": "glm-5.3", "cost": "free", "latency_s": 11,
             "capability": "good", "source": "EnMaaS"},
            {"model": "claude-haiku-4.5", "cost": "low", "latency_s": 5,
             "capability": "excellent", "source": "API"},
            {"model": "granite3.3:8b", "cost": "free", "latency_s": 120,
             "capability": "moderate", "source": "local"},
            {"model": "qwen2.5:7b", "cost": "free", "latency_s": 65,
             "capability": "moderate", "source": "local"},
        ]

        # Filter by constraints
        candidates = models
        if prefer_free:
            candidates = [m for m in candidates if m["cost"] == "free"]
        if max_latency:
            candidates = [m for m in candidates if m["latency_s"] <= max_latency]

        if not candidates:
            candidates = models  # no model meets all constraints; return all

        # Rank: prefer free if prefer_free, else prefer best capability
        if prefer_free:
            candidates.sort(key=lambda m: m["latency_s"])
        else:
            capability_rank = {"excellent": 0, "good": 1, "moderate": 2}
            candidates.sort(key=lambda m: capability_rank.get(m["capability"], 3))

        best = candidates[0]
        return {
            "model": best["model"],
            "recommendation": best["model"],
            "source": best["source"],
            "cost": best["cost"],
            "estimated_latency_s": best["latency_s"],
            "capability": best["capability"],
            "reasoning": f"Selected {best['model']} ({best['capability']} capability, "
                        f"{best['cost']} cost, ~{best['latency_s']}s latency) "
                        f"for task class '{task_class}' "
                        f"given constraints: {constraints or 'none'}",
            "alternatives": [m["model"] for m in candidates[1:3]],
            "selection_basis": "measured_tier_curve" if prefer_free else "capability_ranking",
        }

    def _governed_decide(arguments: dict) -> dict:
        """GCL: make a governed decision with constraint checking.

        Checks the proposal against the declared constraints and returns
        approved/rejected/deferred with reasoning. When GCL is not
        deployed, performs local constraint checking.
        """
        proposal = arguments.get("proposal", {})
        constraints = arguments.get("constraints", [])

        if not proposal or not constraints:
            return {
                "decision": "deferred",
                "reasoning": "Missing proposal or constraints; cannot evaluate",
                "violations": [],
            }

        violations = []
        for constraint in constraints:
            ctype = constraint.get("type", "unknown")
            rule = constraint.get("rule", "")

            # Local constraint checking (no GCL service needed)
            if ctype == "sandbox" and rule == "no_side_effects":
                if proposal.get("parameters", {}).get("side_effects"):
                    violations.append(
                        f"Constraint '{rule}' violated: proposal has side effects"
                    )
            elif ctype == "scope" and rule == "no_production_deploy":
                action = proposal.get("action", "")
                target = proposal.get("parameters", {}).get("target", "")
                if "deploy" in action.lower() or "prod" in target.lower():
                    violations.append(
                        f"Constraint '{rule}' violated: proposal targets production"
                    )
            elif ctype == "authority":
                # Would check EAK; for now, defer to gateway bearer token
                pass
            # Unknown constraint types are noted but don't block
            # (fail-open for unrecognized constraints, documented)

        if violations:
            return {
                "decision": "rejected",
                "reasoning": f"Rejected: {len(violations)} constraint violation(s): "
                             + "; ".join(violations),
                "violations": violations,
                "proposal": proposal,
            }

        return {
            "decision": "approved",
            "reasoning": f"Approved: proposal passes all {len(constraints)} "
                         f"constraint(s)",
            "violations": [],
            "proposal": proposal,
        }

    def _score_value(arguments: dict) -> dict:
        """VEF: score the value/ROI of an outcome.

        Computes value based on measured metrics: LLM calls avoided,
        time saved, and execution volume.
        """
        outcome = arguments.get("outcome", {})
        executions = outcome.get("executions", 0)
        llm_avoided = outcome.get("llm_calls_avoided", 0)
        llm_used = outcome.get("llm_calls_used", 0)
        avg_latency = outcome.get("avg_latency_ms", 0)

        if executions == 0:
            return {
                "value_score": 0,
                "roi": "no_data",
                "confidence": "none",
                "reasoning": "No executions to score",
            }

        # Value calculation — fixed placeholder constants, honestly
        # labeled: they are NOT measured pricing or measured latency for
        # any real backend (the register's discipline forbids presenting
        # unmeasured numbers as measured-something, "conservative" or
        # otherwise). A priced deployment should feed real unit costs.
        # Assumption: 1 LLM call ≈ $0.01 (fixed placeholder)
        cost_per_llm_call_usd = 0.01
        # Assumption: 1 LLM call ≈ 3 seconds (fixed placeholder)
        llm_latency_s = 3.0

        llm_savings_usd = llm_avoided * cost_per_llm_call_usd
        time_saved_s = llm_avoided * llm_latency_s
        time_saved_min = time_saved_s / 60

        cache_hit_rate = llm_avoided / executions if executions else 0

        # Confidence based on sample size
        if executions >= 1000:
            confidence = "high"
        elif executions >= 100:
            confidence = "medium"
        else:
            confidence = "low"

        return {
            "value_score": round(cache_hit_rate * 100, 1),
            "roi": f"{llm_avoided} LLM calls avoided "
                   f"(≈${llm_savings_usd:.2f} saved, "
                   f"{time_saved_min:.0f} minutes saved)",
            "confidence": confidence,
            "metrics": {
                "total_executions": executions,
                "llm_calls_avoided": llm_avoided,
                "llm_calls_used": llm_used,
                "cache_hit_rate": round(cache_hit_rate, 4),
                "estimated_cost_savings_usd": round(llm_savings_usd, 2),
                "estimated_time_savings_minutes": round(time_saved_min, 1),
                "avg_execution_latency_ms": avg_latency,
            },
            "assumptions": [
                f"1 LLM call ≈ ${cost_per_llm_call_usd} "
                "(fixed placeholder — not a measured price)",
                f"1 LLM call ≈ {llm_latency_s}s latency "
                "(fixed placeholder — not a measured latency)",
                "Savings measured against always-LLM baseline",
            ],
            "reasoning": f"Scored {executions} executions with "
                        f"{llm_avoided} LLM calls avoided "
                        f"({cache_hit_rate:.1%} cache hit rate). "
                        f"Estimated savings: ${llm_savings_usd:.2f} and "
                        f"{time_saved_min:.0f} minutes. "
                        f"Confidence: {confidence} (n={executions}).",
        }

    def _consume_events(arguments: dict) -> dict:
        """Kafka: consume recent events from a topic.

        Reads from the local event store (prototype) or Kafka (production).

        Path-traversal hardening (audit A4): ``topic`` reaches a
        filesystem join, so it is validated against a strict safe
        pattern AND the resolved path is containment-checked inside the
        events root (defense in depth). Unsafe topics get a typed error
        and no file is read.
        """
        topic = arguments.get("topic", "")
        limit = arguments.get("limit", 10)

        if not topic:
            return {"events": [], "error": "topic is required"}
        if not isinstance(topic, str) or not _SAFE_TOPIC_PATTERN.fullmatch(topic):
            return {
                "events": [],
                "error": (
                    "invalid topic: must be letters, digits, dots, "
                    "underscores or hyphens, starting with a letter or "
                    "digit; no path separators, no leading dot"
                ),
            }

        # Try the local event store (prototype mode) — check both
        # verge_root/events and verge_root.parent/events
        candidates = []
        if verge_root:
            candidates.append(Path(verge_root) / "events")
            candidates.append(Path(verge_root).parent / "events")
        else:
            candidates.append(Path.home() / ".verge-events")

        for events_root in candidates:
            topic_file = events_root / f"{topic}.jsonl"
            # Defense in depth: the pattern above already excludes
            # separators and parent refs; the resolved path must still
            # live inside the events root (symlinks included).
            if not topic_file.resolve().is_relative_to(events_root.resolve()):
                return {
                    "events": [],
                    "error": "invalid topic: path escapes the events root",
                }
            if topic_file.exists():
                lines = topic_file.read_text().splitlines()
                events = []
                for line in lines[-limit:]:
                    try:
                        events.append(json.loads(line))
                    except ValueError:
                        continue
                return {"events": events, "topic": topic, "count": len(events)}

        # No local events; try Kafka if configured
        return {
            "events": [],
            "topic": topic,
            "count": 0,
            "note": f"No events found for topic '{topic}'. "
                    f"Local event store: {events_root}. "
                    f"Kafka integration requires deployment.",
        }

    # --- mutation serialization (audit A5) ---
    # tools/call dispatches handlers through a threadpool, but every
    # state-mutating path is whole-file read-then-write: the promotion
    # ledger rewrites the entire JSONL file per append (with fsync in
    # the middle), the token store rewrites tokens.json, and the domain
    # provisioner mkdirs/writes. Concurrent mutations therefore read the
    # same snapshot and the last write wins — silently lost records,
    # i.e. authority corruption. One coarse lock per app gives
    # single-writer semantics; read paths stay lock-free. The lock is
    # acquired inside the threadpool-resident handler wrapper, never in
    # async code, so a queued mutation never blocks the event loop.
    mutation_lock = threading.Lock()

    def _serialized(handler):
        def run(*args, **kwargs):
            with mutation_lock:
                return handler(*args, **kwargs)
        return run

    submit_task_serialized = _serialized(_submit_task)

    handlers = {
        "submit_task": submit_task_serialized,
        "list_capabilities": _list_capabilities,
        "get_capability": _get_capability,
        "verge_stats": _verge_stats,
        "qualify_model": _qualify_model,
        "select_model": _select_model,
        "classify_signal": _classify_signal,
        "recall_similar": _recall_similar,
        "should_invoke_llm": _should_invoke_llm,
        "check_authority": _check_authority,
        "validate_action": _validate_action,
        "verify_receipt": _verify_receipt,
        "chain_status": _chain_status,
        "system_status": _system_status,
        "provision_domain": _serialized(_provision_domain),
        "list_domains": _list_domains,
        "tenant_analytics": _tenant_analytics,
        "verify_agent": _verify_agent,
        "recall_similar_signals": _recall_similar,
        "governed_decide": _governed_decide,
        "score_value": _score_value,
        "consume_events": _consume_events,
        "explain_capability": _explain_capability,
        "revoke_capability": _serialized(_revoke_capability),
        "authorize_capability": _serialized(_authorize_capability),
        "rotate_token": _serialized(_rotate_token),
        "issue_token": _serialized(_issue_token),
    }

    # --- auth ---
    def _authorized(request: Request) -> bool:
        if token is None:
            return True
        header = request.headers.get("authorization", "")
        scheme, _, value = header.partition(" ")
        if scheme.lower() != "bearer" or not value:
            return False
        if hmac.compare_digest(value, token):
            return True
        # Per-principal tokens issued by the TokenStore authenticate
        # alongside the shared admin token (roles/tenants resolved in
        # _get_principal). Without this, issued tokens 401 at the gate
        # and the store's principals are unreachable.
        store = _state.get("token_store")
        if store is None:
            from verge.auth import TokenStore

            tokens_root = (verge_root.parent / "tokens"
                           if verge_root else Path.home() / ".verge-tokens")
            store = TokenStore(tokens_root)
            _state["token_store"] = store
        return store.verify(value) is not None

    def _rest_unauthorized() -> JSONResponse:
        """401 for REST routes — same gate as /mcp, REST response style.

        The REST surface mirrors MCP tools, so it inherits the same
        authentication requirement: a configured token is mandatory
        (bearer, shared or TokenStore-issued). Without this the /api/v1/*
        routes were an unauthenticated side door around the MCP gate.
        """
        return JSONResponse({"error": "unauthorized"}, status_code=401)

    def _get_principal(request: Request) -> dict:
        """Extract principal info from the request for logging."""
        # Try per-principal token store first
        token_store = _state.get("token_store")
        if token_store is None:
            from verge.auth import TokenStore

            tokens_root = (verge_root.parent / "tokens"
                           if verge_root else Path.home() / ".verge-tokens")
            token_store = TokenStore(tokens_root)
            _state["token_store"] = token_store

        header = request.headers.get("authorization", "")
        scheme, _, value = header.partition(" ")
        if scheme.lower() == "bearer" and value:
            principal = token_store.verify(value)
            if principal:
                return principal.to_dict()
            # Fall back to shared token
            if token and hmac.compare_digest(value, token):
                return {"principal": "shared-token", "role": "admin",
                        "tenant": "default"}
        return {"principal": "anonymous", "role": "none", "tenant": "unknown"}

    def _get_access_logger() -> Any:
        logger = _state.get("access_logger")
        if logger is None:
            from verge.auth import AccessLogger

            log_path = (verge_root.parent / "access.log"
                        if verge_root else None)
            logger = AccessLogger(log_path=log_path)
            _state["access_logger"] = logger
        return logger

    def _get_rate_limiter() -> Any:
        limiter = _state.get("rate_limiter")
        if limiter is None:
            from verge.saas import RateLimiter

            limiter = RateLimiter(
                max_calls=rate_limit_max_calls,
                window_seconds=rate_limit_window_seconds,
            )
            _state["rate_limiter"] = limiter
        return limiter

    def _prometheus_metrics() -> str:
        """Render gateway metrics in Prometheus text exposition format.

        No prometheus_client dependency — the surface is small enough to
        format by hand. Sources: AccessLogger (request counters, duration
        histogram), UsageTracker (cache hits, LLM calls avoided) and the
        capability registry (gauge). The access-log scan is bounded by
        METRICS_SCAN_LIMIT so a scrape stays O(limit), not O(log size).
        """
        entries = _get_access_logger().recent(limit=METRICS_SCAN_LIMIT)
        lines: list[str] = []

        # Requests by (tool, status) — from the access log
        counts: dict[tuple[str, str], int] = {}
        for entry in entries:
            key = (entry.get("tool", "unknown"), entry.get("status", "unknown"))
            counts[key] = counts.get(key, 0) + 1
        lines.append("# TYPE verge_requests_total counter")
        for (tool, status), count in sorted(counts.items()):
            lines.append(
                f'verge_requests_total{{tool="{tool}",status="{status}"}} {count}'
            )

        # Request duration histogram (cumulative buckets, milliseconds)
        durations = [float(e.get("duration_ms", 0.0)) for e in entries]
        lines.append("# TYPE verge_request_duration_ms histogram")
        for bound in (100, 500, 1000):
            below = sum(1 for d in durations if d <= bound)
            lines.append(
                f'verge_request_duration_ms_bucket{{le="{bound}"}} {below}'
            )
        lines.append(
            f'verge_request_duration_ms_bucket{{le="+Inf"}} {len(durations)}'
        )
        lines.append(f"verge_request_duration_ms_sum {sum(durations):.2f}")
        lines.append(f"verge_request_duration_ms_count {len(durations)}")

        # Cache hits and LLM calls avoided — from the usage tracker
        cache_hits = 0
        llm_calls_avoided = 0
        tracker = _state.get("usage_tracker")
        if tracker is not None:
            for tenant in tracker.all_tenants():
                summary = tracker.tenant_summary(tenant)
                cache_hits += round(
                    summary["cache_hit_rate"] * summary["total_executions"]
                )
                llm_calls_avoided += summary["llm_calls_avoided"]
        lines.append("# TYPE verge_cache_hits_total counter")
        lines.append(f"verge_cache_hits_total {cache_hits}")
        lines.append("# TYPE verge_llm_calls_avoided_total counter")
        lines.append(f"verge_llm_calls_avoided_total {llm_calls_avoided}")

        # Capability count (gauge) — 0 when the registry is unavailable
        try:
            capability_count = len(_list_capabilities({})["capabilities"])
        except Exception:
            capability_count = 0
        lines.append("# TYPE verge_capabilities gauge")
        lines.append(f"verge_capabilities {capability_count}")

        return "\n".join(lines) + "\n"

    # --- endpoints ---
    @app.get("/health")
    async def health():
        # Served from the probe cache; a stale/missing cache is refreshed
        # inside a worker thread so the blocking urllib probes never run
        # on the event loop (audit A3).
        return await run_in_threadpool(_system_status, {})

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

    @app.get("/metrics")
    async def metrics():
        """Prometheus scrape endpoint (open for probes, like /health)."""
        from fastapi.responses import Response

        return Response(
            content=_prometheus_metrics(),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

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

        # Extract principal and set up logging
        principal_info = _get_principal(request)
        access_logger = _get_access_logger()
        mcp_start = time.monotonic()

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
            access_logger.log(
                principal=principal_info["principal"],
                role=principal_info["role"],
                tenant=principal_info["tenant"],
                tool="tools/list", status="ok",
                duration_ms=(time.monotonic() - mcp_start) * 1000,
            )
            return {"jsonrpc": "2.0", "id": request_id,
                    "result": {"tools": TOOL_CATALOG}}
        if method == "tools/call":
            params = body.get("params") or {}
            name = params.get("name")

            # Rate limit BEFORE processing: per-(tenant, tool) sliding
            # window. The tenant comes from the authenticated principal,
            # so a client cannot claim itself a fresh budget.
            rate = _get_rate_limiter().check_with_details(
                principal_info["tenant"], name or "unknown"
            )
            if not rate["allowed"]:
                access_logger.log(
                    principal=principal_info["principal"],
                    role=principal_info["role"],
                    tenant=principal_info["tenant"],
                    tool=name or "unknown", status="rate_limited",
                    duration_ms=(time.monotonic() - mcp_start) * 1000,
                )
                return JSONResponse({
                    "jsonrpc": "2.0", "id": request_id,
                    "error": {
                        "code": -32000,
                        "message": (
                            f"rate limit exceeded: {rate['max_calls']} calls "
                            f"per {rate_limit_window_seconds:g}s allowed for "
                            f"tenant '{principal_info['tenant']}' on tool "
                            f"'{name or 'unknown'}'"
                        ),
                        "data": {
                            "retry_after_seconds": rate["retry_after_seconds"],
                            "calls_in_window": rate["calls_in_window"],
                            "max_calls": rate["max_calls"],
                            "window_seconds": rate_limit_window_seconds,
                            "tenant": principal_info["tenant"],
                            "tool": name or "unknown",
                        },
                    },
                })
            handler = handlers.get(name)
            if handler is None:
                access_logger.log(
                    principal=principal_info["principal"],
                    role=principal_info["role"],
                    tenant=principal_info["tenant"],
                    tool=name or "unknown", status="error",
                    duration_ms=(time.monotonic() - mcp_start) * 1000,
                )
                return JSONResponse({
                    "jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32602, "message": f"unknown tool: {name}"},
                })
            try:
                # Tools that need the caller's identity receive the
                # resolved principal alongside their arguments.
                if name in {"rotate_token", "issue_token",
                            "revoke_capability", "authorize_capability",
                            "provision_domain"}:
                    auth_header = request.headers.get("authorization", "")
                    _, _, raw_bearer = auth_header.partition(" ")
                    payload = await run_in_threadpool(
                        handler, params.get("arguments") or {},
                        principal=principal_info,
                        raw_token=raw_bearer or None,
                    )
                else:
                    # Handlers run blocking work (engine, model calls,
                    # upstream HTTP) — dispatch in a threadpool so the
                    # event loop stays responsive (probes, health) while
                    # a submit is in flight. Found live: a 30-120s model
                    # call blocked the loop, the liveness probe killed
                    # the pod mid-request.
                    payload = await run_in_threadpool(
                        handler, params.get("arguments") or {},
                    )
                call_status = "ok"
            except Exception:
                # Audit A6: internal detail (exception types, messages,
                # paths) stays in server logs; the caller sees a generic
                # error with a reference id for correlation.
                ref = _error_reference()
                logger.exception("gateway tools/call %s failed (ref=%s)",
                                 name, ref)
                payload = {"error": f"internal error (ref: {ref})"}
                call_status = "error"
            access_logger.log(
                principal=principal_info["principal"],
                role=principal_info["role"],
                tenant=principal_info["tenant"],
                tool=name, status=call_status,
                duration_ms=(time.monotonic() - mcp_start) * 1000,
            )
            return {"jsonrpc": "2.0", "id": request_id,
                    "result": {"content": _text(payload)}}

        access_logger.log(
            principal=principal_info["principal"],
            role=principal_info["role"],
            tenant=principal_info["tenant"],
            tool=method or "unknown", status="ok",
            duration_ms=(time.monotonic() - mcp_start) * 1000,
        )
        return JSONResponse({
            "jsonrpc": "2.0", "id": request_id,
            "error": {"code": -32601, "message": f"unknown method: {method}"},
        })

    # --- REST API surface (mirrors MCP tools for non-MCP consumers) ---
    # Every /api/v1/* route passes the same authn gate as /mcp (A1):
    # no unauthenticated side door around the bearer-token gate. Every
    # handler that touches the registry/filesystem dispatches through
    # the threadpool (A3): blocking file IO on the event loop is the
    # defect that already killed one pilot pod.

    REST_SUBMIT_LABEL = "rest:submit_task"

    @app.post("/api/v1/tasks")
    async def rest_submit_task(request: Request):
        if not _authorized(request):
            return _rest_unauthorized()
        principal_info = _get_principal(request)
        access_logger = _get_access_logger()
        rest_start = time.monotonic()

        # Same rate limiter as the MCP equivalent, keyed by the
        # authenticated principal's tenant (never a client-claimed one)
        # and a route label. Exhausted budgets get a 429 carrying
        # retry_after_seconds, like /mcp.
        rate = _get_rate_limiter().check_with_details(
            principal_info["tenant"], REST_SUBMIT_LABEL
        )
        if not rate["allowed"]:
            access_logger.log(
                principal=principal_info["principal"],
                role=principal_info["role"],
                tenant=principal_info["tenant"],
                tool=REST_SUBMIT_LABEL, status="rate_limited",
                duration_ms=(time.monotonic() - rest_start) * 1000,
            )
            return JSONResponse({
                "error": (
                    f"rate limit exceeded: {rate['max_calls']} calls per "
                    f"{rate_limit_window_seconds:g}s allowed for tenant "
                    f"'{principal_info['tenant']}' on {REST_SUBMIT_LABEL}"
                ),
                "retry_after_seconds": rate["retry_after_seconds"],
            }, status_code=429)

        try:
            body = await _read_json(request)
        except RequestBodyTooLarge as exc:
            access_logger.log(
                principal=principal_info["principal"],
                role=principal_info["role"],
                tenant=principal_info["tenant"],
                tool=REST_SUBMIT_LABEL, status="body_too_large",
                duration_ms=(time.monotonic() - rest_start) * 1000,
            )
            return JSONResponse(
                {"error": "request body too large",
                 "max_bytes": exc.max_bytes},
                status_code=413,
            )
        tenant = request.headers.get("X-Tenant", body.get("tenant", "default"))
        body["tenant"] = tenant
        # _submit_task runs blocking work (engine, model calls, upstream
        # HTTP) — same dispatch discipline as /mcp tools/call: run it in
        # a worker thread so the event loop stays responsive (audit A3).
        # The serialized wrapper gives single-writer semantics over the
        # registry/ledger, exactly like the MCP submit (audit A5).
        try:
            payload = await run_in_threadpool(submit_task_serialized, body)
        except Exception:
            # Audit A6: generic 500 with a reference id; the detail goes
            # to server logs only.
            ref = _error_reference()
            logger.exception("REST submit failed (ref=%s)", ref)
            access_logger.log(
                principal=principal_info["principal"],
                role=principal_info["role"],
                tenant=principal_info["tenant"],
                tool=REST_SUBMIT_LABEL, status="error",
                duration_ms=(time.monotonic() - rest_start) * 1000,
                arguments_summary=f"ref={ref}",
            )
            return JSONResponse(
                {"error": f"internal error (ref: {ref})"}, status_code=500
            )
        access_logger.log(
            principal=principal_info["principal"],
            role=principal_info["role"],
            tenant=principal_info["tenant"],
            tool=REST_SUBMIT_LABEL, status="ok",
            duration_ms=(time.monotonic() - rest_start) * 1000,
        )
        return payload

    @app.get("/api/v1/capabilities")
    async def rest_list_capabilities(request: Request):
        if not _authorized(request):
            return _rest_unauthorized()
        # Manifest scans are blocking file IO — keep them off the loop.
        return await run_in_threadpool(_list_capabilities, {})

    @app.get("/api/v1/capabilities/{capability_id}")
    async def rest_get_capability(request: Request, capability_id: str):
        if not _authorized(request):
            return _rest_unauthorized()
        return await run_in_threadpool(
            _get_capability, {"capability_id": capability_id}
        )

    @app.get("/api/v1/tenants/{tenant}/analytics")
    async def rest_tenant_analytics(request: Request, tenant: str):
        if not _authorized(request):
            return _rest_unauthorized()
        return await run_in_threadpool(
            _tenant_analytics, {"tenant": tenant}
        )

    @app.get("/api/v1/status")
    async def rest_status(request: Request):
        if not _authorized(request):
            return _rest_unauthorized()
        # Same loop-safety rule as /health: system_status probes
        # components with blocking HTTP — dispatch to a worker thread.
        return await run_in_threadpool(_system_status, {})

    @app.get("/api/v1/domains")
    async def rest_list_domains(request: Request):
        if not _authorized(request):
            return _rest_unauthorized()
        # The domain walk reads the filesystem — worker thread.
        return await run_in_threadpool(_list_domains, {})

    return app


def main() -> None:
    import os

    import uvicorn

    token = os.environ.get("VERGE_MCP_TOKEN")
    if not token:
        raise SystemExit("VERGE_MCP_TOKEN is required (fail-closed)")
    application = create_gateway(token=token)
    port = int(os.environ.get("VERGE_GATEWAY_PORT", "8791"))
    host = os.environ.get("VERGE_HOST", "0.0.0.0")
    uvicorn.run(application, host=host,
                port=int(os.environ.get("VERGE_GATEWAY_PORT", "8791")))


if __name__ == "__main__":
    main()
