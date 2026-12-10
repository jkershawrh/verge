# DESIGN — Gateway decomposition (structuring the create_gateway monolith)

Status: PROPOSAL (design only — no implementation in this document).
Owner: principal. Addresses the known structural debt recorded in
ARCHITECTURE.md:93-97 ("`gateway.py` is a ~2,300-line closure-based
monolith carrying 15% of the codebase with private-attribute reach-ins —
audit top-10 risk #4"). Behavior-preserving refactor: NO handler semantics,
tool catalog, or contracts change.

Current size: gateway.py is 2,417 lines (measured); `create_gateway`
spans gateway.py:496-2398 with ~40 nested functions capturing closures over
one `_state: dict[str, Any]` (gateway.py:530).

## Purpose

The gateway works and is well-tested — this decomposition exists because the
structure now actively taxes every change: the mutation lock, the auth
resolution, the lazy singletons and the dispatch rules are all private
closure state, so every hardening round (D-018, D-020 rounds; commits
`f8871d9`, `c5386ca`) had to reach further into one function. Engineering
rounds planned (principal authn, corroboration ladder, multi-writer locks)
each touch this file. The decomposition extracts explicit modules behind
the SAME public API so those rounds land in small diffable units — while
the existing 1,195-test matrix (EVIDENCE_REGISTER freshness note; measured
2026-12-10, 1,195 without / 1,197 with the ARE service) stays green at
every step.

Note: the frozen gate is the register's 1,195/1,197, not any larger number
floating in issue text; the matrix is re-measured per slice.

## The seams the monolith currently hides (be concrete)

1. **The `_state` dict is an implicit DI container** (gateway.py:530) with
   keys `verge`, `usage_tracker`, `token_store`, `access_logger`,
   `rate_limiter`, `provisioner`, each lazily initialized by whichever
   closure touches it first — from at least four different places
   (gateway.py:792-796, 1381-1389, 1950-1959, 1995-2016). Nothing declares
   which keys exist, who owns them, or the order they can appear.
2. **Sibling-path derivation is scattered.** tokens root =
   `verge_root.parent / "tokens"` (gateway.py:1955-1957, 1978-1980);
   access log = `verge_root.parent / "access.log"` (gateway.py:2000-2001);
   domains root = `verge_root.parent / "domains"`
   (gateway.py:1340-1344); events root checks two candidates
   (gateway.py:1847-1854). The VERGE_ROOT-drives-everything rule
   (gateway.py:517-524, the OpenShift arbitrary-UID crash) lives as
   comments at each site instead of one resolver.
3. **Authn/authz is split across three closures with different knowledge**:
   `_authorized` (bearer check + lazy token store, gateway.py:1938-1959),
   `_get_principal` (token → principal dict, shared-token admin fallback at
   gateway.py:1990-1992), and inline role string-compares at every admin
   tool (gateway.py:1026, 1064, 1183, 1360-1366). The role table is not
   data; it is five copies of `principal.get("role") != "admin"`.
4. **The dispatch rules are if-lists, not data**: identity-bearing tools
   hard-coded (gateway.py:2218-2220), mutating tools wrapped one-by-one
   (gateway.py:1905, 1922, 1931-1934), rate-limit keying repeated per route
   (gateway.py:2171-2201, 2291-2309).
5. **Probe cache is closure-captured mutable state** (gateway.py:608-633)
   keyed by component name, with its own TTL env read (gateway.py:610-621).
6. **Config is read at four different lifetimes**: create-time args
   (gateway.py:496-502), per-call env (cascade/evalcards URLs,
   gateway.py:562-577; probe timeout, gateway.py:578-598; body cap,
   gateway.py:76-90), module constants (METRICS_SCAN_LIMIT,
   gateway.py:489), and lazy import-time env in `main`
   (gateway.py:2401-2413). Decomposition must preserve each lifetime
   exactly — several are deliberate per-call (tests point services without
   rebuilding, gateway.py:563-567).
7. **Handler signatures are already inconsistent**: identity tools take
   `(arguments, principal=None, raw_token=None)`, everything else takes
   `(arguments)` (gateway.py:2218-2237) — the dispatch has a hidden
   two-class system.

## Requirements (numbered, testable)

- **DEC-1 (public API frozen).** `from verge.gateway import create_gateway`
  and `python -m verge.gateway` (gateway.py:2401-2413) keep working
  verbatim; every existing test file runs unmodified.
- **DEC-2 (catalog frozen).** `tools/list` returns the same 27-tool
  catalog, same names/descriptions/schemas (the count is test-pinned,
  EVIDENCE row 42 "26→27 count pin"). TOOL_CATALOG moves as a verbatim
  block.
- **DEC-3 (wire behavior frozen).** JSON-RPC error codes (-32001,
  -32002/-413, -32000 rate-limit, -32602, -32601), HTTP statuses
  (401/413/429/500), the rate-limit response payload
  (`retry_after_seconds`, `calls_in_window`, … gateway.py:2182-2201),
  refusal-note wording, and access-log field shapes are byte-identical.
  Several tests assert these strings.
- **DEC-4 (single-writer semantics preserved).** The per-app
  `mutation_lock` (gateway.py:1897) keeps: acquired inside
  threadpool-resident wrappers, never on the event loop
  (gateway.py:1886-1903); the same tool set serialized; the
  single-writer invariant stays pinned by
  tests/unit/test_gateway_mutation_lock.py:166-199.
- **DEC-5 (state is explicit).** `_state` is replaced by an object with
  named, typed, lazily-initialized fields; no `dict.get` reach-ins remain
  inside extracted modules (grep-able test: `grep '_state' src/verge/
  gateway/` returns nothing after the final slice).
- **DEC-6 (policy tables are data).** Tool metadata (mutating?
  identity-bearing? required roles? rate-limit label) becomes a declarative
   table driving dispatch; adding a tool touches the table + one handler.
- **DEC-7 (slice discipline).** One slice lands per commit; the full
  five-part matrix is green at every commit boundary
  (uv run python rubric/score.py, AGENTS.md:29-37). If any frozen test
  must change, the slice is not behavior-preserving: revert it and re-cut.

## Design

### Target layout — `src/verge/gateway/` package (gateway.py becomes a shim)

```
src/verge/gateway/
  __init__.py        # re-export create_gateway, TOOL_CATALOG (DEC-1/2)
  __main__.py        # the current main() body (gateway.py:2401-2413)
  problems.py        # RequestBodyTooLarge, _read_json, _error_reference,
                     # _body_too_large_jsonrpc (module-level already,
                     # gateway.py:63-138)
  config.py          # env readers with their EXISTING lifetimes preserved
                     # (VERGE_ROOT sibling resolver — one home for seam 2)
  state.py           # GatewayState: named lazy singletons (seam 1):
                     # verge(), usage_tracker, token_store, access_logger,
                     # rate_limiter, provisioner
  catalog.py         # TOOL_CATALOG, verbatim (gateway.py:145-483)
  dispatch.py        # the tool metadata TABLE (DEC-6) + handlers registry:
                     #   {name, handler, mutating, principal, roles, label}
  serialize.py       # mutation_lock + _serialized wrapper + lock policy
                     # (gateway.py:1886-1903)
  authz.py           # _authorized, _get_principal, role table (seam 3)
  probes.py          # probe cache + component availability (seam 5)
  metrics.py         # _prometheus_metrics (gateway.py:2018-2079)
  explain.py         # _build_explanation + _explain_capability bodies
                     # (gateway.py:1435-1630)
  tools/
    registry_view.py # list/get/stats/explain readers (engine-backed)
    submit.py        # _submit_task + _extra_examples (gateway.py:713-832)
    authority.py     # revoke/authorize (gateway.py:1043-1273)
    identity.py      # issue/rotate token (gateway.py:986-1041)
    proxies.py       # cascade/evalcards/are/eak/guardian/passport calls
    platform.py      # domains, tenant analytics, consume_events, status
    heuristics.py    # select_model, governed_decide, score_value —
                     #   honest label: local heuristic surfaces
  http/
    jsonrpc.py       # /mcp route + dispatch loop (gateway.py:2125-2268)
    rest.py          # /api/v1/* (gateway.py:2270-2396)
    observability.py # /health /metrics /dashboard /docs /redoc
```

Handler signature normalized to `(state, arguments, principal=None,
raw_token=None)`; the dispatch adapter passes `None` where today's
non-identity handlers get nothing — internally invisible, wire-identical.

### Migration order (strangler; one slice per commit; matrix green each)

The order runs from leaf (no state) to root (route bodies), so each slice
has the fewest captured names to free:

1. **problems.py + config.py** — pure moves of already-module-level helpers
   (gateway.py:47-138). No closure changes. Green gate = whole matrix.
2. **state.py, first singleton (token_store)** — introduce
   `GatewayState.token_store()`; rewire the three lazy-init sites
   (`_authorized` 1950-1959, `_get_principal` 1974-1981, handlers). The
   dict is still present; one key at a time migrates. Sub-slices:
   access_logger → rate_limiter → usage_tracker → provisioner → verge.
3. **authz.py** — move `_authorized`/`_get_principal`/`_rest_unauthorized`
   over `state`; extract the role table (DEC-6) BUT keep the inline checks
   calling it (behavior identical; checks collapse into dispatch later).
4. **catalog.py + dispatch.py tables** — move TOOL_CATALOG verbatim; add
   the metadata table alongside the existing handlers dict (the dict is
   still closures; the table only annotates).
5. **tools/ extraction, least-coupled first**:
   a. heuristics.py (arguments-only, gateway.py:1632-1819),
   b. proxies.py (env-config helpers),
   c. platform.py (state.provisioner/tracker),
   d. registry_view.py + explain.py (state.verge()),
   e. submit.py (state.verge() + tracker + serialization wrapper),
   f. identity.py (state.token_store + principal),
   g. authority.py (state.verge() + principal + hashing — the
      security-sensitive slice; lands alone, reviewed alone).
   Each nested function becomes a module function over `state`;
   `handlers[name]` becomes `partial(...)`/thin closures so dispatch sees
   identical callables.
6. **serialize.py** — mutation lock wrapper generated from the
   `mutating` table column; the lock itself, its acquisition site
   (threadpool-resident), and its scope are UNTOUCHED (DEC-4).
7. **http/** — /mcp loop first (dispatch now table-driven), then REST
   routes, then observability. `create_gateway` shrinks to: config
   resolve → state construct → table build → app assembly.
8. **The shim** — gateway.py reduced to `from verge.gateway import …`
   or deleted in favor of the package (DEC-1 holds either way; keep the
   shim one release before deletion).

### What NOT to change (in scope of this design, forever)

- Handler semantics and response payload shapes — the 119-test surface
  below pins them.
- The 27-tool catalog and inputSchemas.
- The mutation-lock semantics and its tool scope; the threadpool dispatch
  discipline for blocking work (audit A3 — found live: a 30-120 s model
  call killed the pod via liveness probe, gateway.py:2229-2237); error-
  hygiene ref ids (audit A6, gateway.py:2239-2247); body caps; traversal
  validation (gateway.py:51-56, 1373-1399, 1832-1874).
- Env var names, defaults, and read lifetimes (per-call reads are
  load-bearing for tests — gateway.py:563-567).
- The known structural debt's OTHER half: the `mcp_server.py` /
  gateway dual-server divergence stays as-is (ARCHITECTURE.md:95-96 —
  separate decision); `dashboard.py` stays single-file.

## Reuse map

| Component | Class | Use |
|---|---|---|
| fastapi/starlette | existing deps (D-009-adjacent amends in D-008) | unchanged — decomposition is internal structure, no framework change |
| verge.integrations / oracle / saas / domain_kit | existing modules | unchanged — the monolith already delegates to them; extraction only removes the closure hop |
| tca suite layout (D-007) | house pattern | module layout mirrors the five-part suite convention; no new tooling |

## Integration seams (what this unlocks)

- DESIGN_PRINCIPAL_AUTHN.md: credentials stamp into `tools/authority.py` +
  `authz.py` instead of a 2,400-line closure — its Phase 2 slice touches
  two small modules.
- DESIGN_AUTHORIZE_CORROBORATION.md: the adjudicator hooks
  `tools/authority.py` + `dispatch.py` tables (rung flags per tool).
- DESIGN_MULTIWRITER_LEDGER.md: process-level locking wraps
  `serialize.py` — one site, not five.
- No seam changes outside the package: wiring, registry, engine untouched.

## Test strategy (the frozen surface)

The existing files ARE the regression contract — they run unmodified at
every slice boundary (DEC-7). Direct gateway-surface tests, counted:

| File | tests | File | tests |
|---|---|---|---|
| test_gateway_proxy_truth.py | 13 | test_mcp_auth.py | 5 |
| test_rest_api.py | 11 | test_health_probe_cache.py | 4 |
| test_gateway_hardening.py | 10 | test_gateway_analytics.py | 4 |
| test_capability_revocation_mcp.py | 10 | test_event_loop_blocking.py | 4 |
| test_capability_authorization_mcp.py | 10 | test_error_hygiene.py | 4 |
| test_traversal_hardening.py | 9 | test_token_rotation.py | 3 |
| test_full_stack_tools.py | 8 | test_gateway_probe_timeout.py | 3 |
| test_gateway.py | 7 | test_gateway_mutation_lock.py | 3 |
| test_gateway_body_cap.py | 7 | test_gateway_mechanics.py | 3 |
| test_gateway_root_resolution.py | 1 | | |

119 direct, plus the journey-level suites at each slice boundary:
tests/integration/test_capability_journeys.py (CBT), the BDD suite, and
the matrix runner (`uv run python rubric/score.py`). Rules:

- **No test rewrites during decomposition.** A slice that forces one is
  miscut (DEC-7) — this is the whole safety property.
- Additive-only characterization aids are permitted (e.g. a golden
  tools/list snapshot) but may never replace an existing assertion.
- After slice 5g (authority) run the suite three times consecutively —
  the mutation-lock and lock-adjacent tests are timing-sensitive
  (test_gateway_mutation_lock.py:132-199) and a flake introduced by
  extraction must be caught in-slice, not downstream.
- DEC-5 gets a structural test (no `_state` reach-ins in extracted
  modules) and DEC-6 a table-completeness test (every catalog name has a
  handler + metadata; the 27-tool pin). Both additive.

## Phased rollout

Slices 1-4 (mechanics): low-risk, land in one week of small commits.
Slices 5a-5f: one tool-group per commit.Slice 5g: reviewed alone. Slices
6-8: dispatch/HTTP last. A partial landing is SAFE at every boundary —
that is the point of the order; if the effort stalls, the landed slices
stand and the remainder keeps running inside the shrinking closure.

## Reversal conditions

- Any slice that cannot land without touching a frozen test → revert that
  slice, re-cut smaller; if the same seam fails twice, record why in
  ARCHITECTURE.md's debt note and stop rather than widen a slice.
- If the package split measurably hurts import time or test collection
  beyond noise (matrix timing before/after is recorded per slice), stop
  after mechanics slices — the debt note is updated with the measurement.
- If a security round (authn/corroboration) must land before the
  decomposition finishes, it lands against the CURRENT structure and the
  slices re-cut around it — security behavior always outranks structure.

## Honest scope notes

- This is structure, not capability: no behavior improves, no risk closes
  by itself. The register rows it eventually feeds (R-16, R-20-residual,
  R-21) get their own designs and evidence.
- It does not deduplicate the two MCP servers (ARCHITECTURE.md:95-96) nor
  remove the heuristic tools whose semantics are honestly labeled
  placeholders (score_value's fixed constants, gateway.py:1767-1775).
- The "audit top-10 risk #4" label is retained, not resolved: reach-ins
  from OTHER modules into gateway internals do not exist today
  (`_build_explanation` is closure-private), and DEC-5 keeps it that way —
  the decomposition's value is making the next four authority/safety rounds
  small commits instead of monolith surgery.
