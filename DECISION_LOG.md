# VERGE Decision Log

Format: ID, date, decision, rationale, alternatives considered, reversal
conditions.

## D-001 — 2026-10-21 — MVP runtime: pure-Python interpreter, not WebAssembly

The charter says "Evaluate WebAssembly as an initial portable execution
target, but select the backend based on measured suitability." With a closed
52-op pure opset, a Python interpreter achieves the same sandbox guarantee
(no eval/exec/import/io, enforced by source-scan test) with zero toolchain
cost and full determinism. WASM adds value only with side-effecting ops or
cross-language portability — neither exists in MVP.
Alternatives: WASM (wasmtime) — rejected for MVP: no measured benefit at this
scope, adds dependency weight. Revisit at Phase 4 with measurements.

## D-002 — 2026-10-21 — Ledger: local hash-chain JSONL stand-in

are-immutable-ledger is the pinned production substrate but requires
PostgreSQL + service deployment. Experiments must be hermetic and
reproducible on a laptop. The JSONL chain implements the identical pattern
(append-only, prev-hash chaining, tamper-detecting verify) and is tested for
it. Upgrade path: swap `HashChainLedger` for the ARE Python SDK behind the
same interface.

## D-003 — 2026-10-21 — Simulated deterministic backends for all experiments

No paid API usage without a configured spending limit (charter §10). All
experiment backends are pure deterministic functions of (task, seed,
identity), labeled `model.kind: "simulated"` in every trace. Real-API
adapters are interface-compatible but only run behind explicit budget
config. Consequence (accepted): E1/E8 demonstrate mechanism, not real-model
independence — recorded in RESEARCH_HYPOTHESES.md.

## D-004 — 2026-10-21 — Cascade integration as domain consumer

Recon confirmed Cascade OSS hard-pins 4 actionability labels. VERGE does not
modify Cascade semantics (charter §L2); it registers its own CascadeAgent
(VERGE task-pattern recognition) against Cascade's published protocol, and
maps verge.task ⇄ cascade.signal (priority→severity). The MVP ships a
documented compatible lane with identical gate semantics; live
cascade-compression service wiring is Phase 2+.

## D-005 — 2026-10-21 — MVP capability scope: pure data transformations only

Permissions contract const-locks `side_effects: "none"`, `network: false`,
`filesystem: false`. Charter §8: "Do not introduce privileged or irreversible
actions in the initial MVP." Side-effecting capabilities require a future
contract major version.

## D-006 — 2026-10-21 — Owner reuse grant recorded

Owner statement (2026-10-21): "anything in my repo is fair game to use."
All jkershawrh repositories — including unlicensed ones (earned-authority-kit,
agent-promotion, governed-cognitive-loop, cost-aware-inference-demo) — are
authorized for code reuse in VERGE. Exclusions: rhpds/launchpad fork
(upstream Red Hat code, reference-only) and any upstream third-party code
retained inside those repos. For any future external release, licensing must
be regularized before publishing those derivatives.

## D-007 — 2026-10-21 — Rubric adoption (TDD/EDD/CDD/BDD/CBT + red/amber/green)

Canonical definitions adopted verbatim from the owner's ecosystem
(`~/.config/opencode/agents/frontend.md`, `tca/rubric/score.py`,
cascade-routing evidence reports): TDD red-first; EDD freeze-before-evaluate;
CDD boundary validation through versioned contracts; BDD given/when/then
including failure paths; CBT capability journeys; RAG statuses never averaged
into production claims. Suite layout mirrors tca. Ordering follows Cascade
house methodology: CDD → TDD → EDD → BDD.

## D-008 — 2026-10-21 — Toolchain: uv + CPython 3.14, editable install

uv 0.11.29 with pinned `uv.lock`; runtime deps minimal (jsonschema only);
dev deps pytest/behave/hypothesis. Hermetic, reproducible, fast.

**Amended 2026-12-10 — decision drift corrected after the audit found
this row no longer described reality.** Runtime deps are jsonschema +
`fastapi` + `uvicorn` (the unified gateway, D-018, made them runtime
dependencies — the row was never updated). `hypothesis` was declared
from day one but never imported by any test or source file; removed
2026-12-10 together with its lock entries (`uv lock` re-resolved from
52 to 49 packages; everything green). The uv that resolves the lock is
now **0.13.8** (was 0.11.29), and the Containerfile builder image is
pinned to that tag (was the moving `uv:latest`). The base image remains
`python:3.12-slim` while `requires-python` floors at 3.10 and local
tooling targets newer CPythons — the small version spread is known and
deliberate; hermetic and reproducible via the lock file, not via a
single interpreter everywhere.

## D-009 — 2026-10-21 — Verification engine decoupled via dependency injection

The verification engine receives `graph_validator` and `executor` as injected
callables (Protocol-typed) instead of importing IR/runtime. Rationale:
independent testability, independent replaceability, and no import-order
coupling while modules are built concurrently. The engine layer wires the
real implementations.

## D-011 — 2026-10-21 — Revoked-content reactivation policy (reviewer W-2)

When identical capability content is re-derived after revocation and fresh
verification passes, the engine issues a ledger-recorded `reactivate`
transition (revoked → candidate → qualify → authorize) rather than refusing
re-admission. Rationale: revocation's purpose — stopping execution of an
untrusted/stale artifact — is honored because execution halts until fresh
static+property+differential verification passes; the full cycle is
audit-visible in the promotion ledger. KNOWN LIMIT (risk R-13): the
revocation reason does not influence the re-authorization decision, and no
permanent-revocation (content-hash blacklist) exists yet. Phase 4 adds a
revocation class (advisory | permanent) and a blacklist gate in admit/
reactivate. This decision was made at implementation time and is now
explicitly governance-documented per the independent reviewer's finding.

## D-012 — 2026-10-21 — Independent review verdict adopted

Cold reviewer (commit `9154610`): SHIP-WITH-CAVEATS. Quality gate and all
six experiments reproduced exactly; invariants verified live; honesty
posture assessed as exemplary. Caveats W-2 (reactivation governance) and
W-5 (evidence-register staleness) remediated same day (R-13 added, register
rows 7–10 updated to GREEN with evidence, duplicate row removed); W-3
(opset expressiveness) risk-registered as R-14.

## D-013 — 2026-10-21 — Phase 5a: real local-model backends + oracle seam

Real models enter via `OllamaBackend` (OpenAI-compatible local endpoint,
`model.kind: "real-api"`, REAL server-side token counts, bounded
retry-with-feedback on format errors, temperature 0 with documented hardware
nondeterminism — rates, not capability ids, are comparable across runs).
Local Ollama models (0.5b–8b, two families) need no API budget; the same
backend targets Folsom vLLM/KServe endpoints when access is sorted
(endpoint-agnostic by design).

The oracle seam: real models have NO `reference` (a model is not its own
ground truth). The engine now takes an injected `oracle_provider`; wiring
supplies task-level ground truth (family references — the task spec, never
the proposer) and skips differential when no oracle exists (property
evidence still gates admission; differential is not a required gate).
First real results (smoke, commit `41067ec`): 7–8b models emit
format-valid, contract-valid, compilable traces at 100% (the hard part);
semantic correctness varies by model and family (granite3.3:8b CORRECT on
abs_sum with self-repair; qwen2.5:7b over-composes on normalize) — wrong
proposals are caught by verification and cost only their tokens, which is
the platform's designed behavior. Prompt template v3 (strategy + stop rule)
is the frozen controlled variable for e1-real/e8-real.

## D-014 — 2026-10-21 — Tiered real-model study design

The capability-threshold curve (proposal validity / admission rate vs model
tier) is the experiment, not a confound: H0's economics favor cheap
proposers + strong verification. Tier ladder: 0.5b → 1.5b/2b → 7b/8b local
(available), Folsom Gaudi 8B/30B (blocked on VPN + kubeconfig), frontier
APIs (blocked on budget authorization).

## D-015 — 2026-10-21 — racmaas authorized for bounded programmatic use

Owner authorization (2026-10-21): racmaas Claude models may be used for
VERGE's real-model experiments despite the standing modality rule reserving
them for non-text work. Scope of the exception: structured graph proposals
only (no conversation/reasoning work), bounded call counts (~tens per
experiment run), real server-side token accounting, keys loaded from the
mode-600 file (`~/.config/opencode/racmaas.key`) and never logged or
serialized. e1-real run-2 uses claude-haiku-4-5 (smoke-verified: correct
minimal program, first attempt, 3s, 1583+234 tokens). The OpenAI-compat
transport (`verge.backends.openai_compat`) is endpoint-agnostic — the same
backend targets vLLM/KServe on Folsom when access is sorted.

## D-016 — 2026-10-21 — Opset v1.2: composed element operations

E13 measured the difficulty frontier: D1 (lexical) clearable, D2
(structural) and D3 (conditional) blocked by the composed-element-ops gap.
The v1.2 design adds three bounded features, each verifiable:

1. **Per-op configs in element chains**: `list.map` config `{"ops": [...]}`
   extended from name-only to `{"op": <name>, "config": {...}}?` per stage.
   Unlocks D2 (chained map.get with different keys per stage).

2. **Composed filter predicates**: `list.filter` accepts the same chain
   form; the final op's output must be boolean (statically checked).
   Unlocks filter-by-field scenarios.

3. **`logic.case` op**: multi-way threshold mapping —
   `logic.case(value, config={"cases": [{"gte": N, "then": V}, ...],
   "default": D})`. Deterministic, first-match semantics. Unlocks D3.

Deliberately EXCLUDED from v1.2: recursion/tree traversal (D4 — requires
a v2 side-effect-class design), multi-list zip (D4-class), arbitrary
nested composition (the verification tractability boundary).

Verification impact: each chain element validates against its op
signature + config shape; logic.case is property-testable (threshold
boundaries, empty cases, single case); the closed-world guarantee is
preserved (no new op families, only composition of existing ops + one
new bounded op).

## D-010 — 2026-10-21 — Ledger is source of truth; manifests are projections

Authority state lives in the append-only promotion ledger; capability
manifest files are rebuildable projections (pattern adopted from
shared-enterprise-memory's ledger+projection architecture). Manifest tampering
is detectable via content-address bindings and ledger replay.

## D-017 — 2026-10-22 — Evaluation card adopted as the qualification artifact (Phase 2 pilot)

The ecosystem converges on the evaluation card (eval-cards repo) as the
single qualification artifact. VERGE's promotion lifecycle adopts it as
a qualification REFERENCE, pilot-mode-gated:

1. **Manifest field (optional, non-breaking)**: `evaluation_card` =
   `{card_uri or card_digest, issued_at, schema_version}`. Stored as-is
   and content-addressed with the rest of the manifest body — a
   different card reference is a different capability. The card itself
   is never vendored into capability content (the graph remains the
   implementation).

2. **Gate**: `CapabilityRegistry(require_evaluation_cards=True)` (env
   `VERGE_REQUIRE_EVALUATION_CARDS`, default False) makes candidate→
   qualified REQUIRE a locally verifiable card reference. Default mode:
   a present card is accepted and validated, never required.

3. **Validation honesty**: structural validation of the reference
   always (defense in depth at admission too). Content is light-validated
   only when locally available (file:// uri or a deposit in
   `root/evaluation-cards/<card_sha256>.json`) against the
   evaluation-card-v1 essentials (schema_version, verdict, construct)
   plus the card's self-declared `card_sha256` binding (eval-cards'
   canonicalization is identical to `verge.hashing`). Unavailable
   content is recorded as `card_verified: false` — never fetched (no
   network; the eval-cards MCP consumer integration is Phase 3).

4. **Evidence transparency**: qualify records carry
   `evidence.evaluation_card` with four separate honest fields
   (`card_required`, `card_present`, `card_structurally_valid`,
   `card_verified`); the registry refuses embedded claims it cannot
   reproduce, and required mode demands the evidence be present.

5. **Required mode is strict on purpose**: a structurally valid
   reference to unavailable content does NOT satisfy
   `require_evaluation_cards` — otherwise the gate would be decorative
   (any 64 hex characters would pass). Unverifiable cards remain
   usable in default pilot mode, recorded honestly.

`explain_capability` surfaces the reference and its verification state.
A verified card reference is qualification evidence, never execution
authority (authorize keeps its independent evidence gate).

## D-018 — 2026-12-09 — Every gateway route is fail-closed authenticated; REST mirrors the MCP gates

An external security audit found the unified gateway's `/api/v1/*`
surface mirroring mutating MCP tools with no authentication, rate
limiting or access logging while `/mcp` was token-gated — an
unauthenticated capability-planting and budget-drain primitive on any
network-reachable deployment (the pilot's route is internet-exposed).
Decision: the bearer gate, rate limiter (keyed on the authenticated
principal's tenant, never a client-claimed one), access logging,
request-body caps (`VERGE_MAX_BODY_BYTES`, default 1 MiB, fail-closed)
and a single-writer mutation lock apply to every route that reads or
mutates state; `/health` stays open for probes. Alternatives: deleting
the REST surface (rejected — non-MCP consumers exist in the product
plan; gated mirroring makes the contract explicit); deferring to the
multi-user phase (rejected — exposure exists today). Reversal: only
behind an authenticating upstream with an explicit trust-boundary note
in DEPLOYMENT.md. Commit `f8871d9`.

## D-019 — 2026-12-09 — Runtime resource hardening: operand caps + cumulative budget, not intra-op interruption

R-18 promised "operand-size caps and intra-op time checks in opset
v1.1.x". An in-process Python interpreter cannot interrupt one op
application, so "intra-op time checks" are illusory; the honest
equivalent bounds the operand space itself: per-value caps at the
`_evaluate` choke point (max_int_bits 20,000; max_string_bytes 1
MiB; max_list_len 100,000) plus a cumulative 64 MiB budget over
memoized results, fail-closed config (the hardening run also surfaced
a genuine fail-open hole: a NaN `timeout_ms` never timed out —
rejected now). The measured attacks (756 MiB amplification; 8.26 s
single multiply) now fail closed in milliseconds, regression-pinned.
Residual, documented in code: the worst legal application is
slow-but-bounded; true interruption arrives with a WASM-style runtime
(D-001 revisit). Commit `49ef1a9`.

## D-020 — 2026-12-10 — Oracle-less authorization is held, not automatic; the second step is an explicit admin act

R-20 meant an oracle-less novel-type capability could reach
policy-automatic authorization on the submitter's own declared
acceptance pair, then serve every tenant. Decision: the engine holds
at `qualified` when the differential tier never ran (no oracle) —
fail-closed default, honest result reason naming the gate — and a
new admin-gated `authorize_capability` tool completes the two-step
flow, enforcing every registry legal-transition/evidence/blacklist
invariant and recording the AUTHENTICATED principal as
`human-approval` in the promotion ledger. Known-family flows
(oracle present, including all simulated and E-series experimental
paths) are byte-identical to before. `VERGE_AUTO_AUTHORIZE_WITHOUT_ORACLE`
restores the old path only as an explicit deployment-level trust
decision (wiring resolves it; the engine reads no env, per D-009).
Operational consequence recorded in DEPLOYMENT.md: the governed-ai-platform
onboarding runner must add an authorize step (or set the opt-in) or
its qualification no longer produces an executable capability.
Reversal conditions: principal authentication (R-16) plus a
consensus/adjudication tier at the authorize step could make a
policy-scoped automatic path sound again. Commit `c5386ca`.
