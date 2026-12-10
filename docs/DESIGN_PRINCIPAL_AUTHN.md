# DESIGN — Principal authentication for promotion records (closes R-16)

Status: PROPOSAL (design only — no implementation in this document).
Owner: principal. Implements ROADMAP.md Phase 6 "Principal authentication (R-16)".
Closes: R-16 (RISK_REGISTER.md:13). Prerequisite for the automatic rungs of
DESIGN_AUTHORIZE_CORROBORATION.md (its R3 requires machine credentials from
this design's Phase 2). Depends on: D-009 (engine decoupling), D-010
(ledger-authoritative authority), D-017 (pilot-flag adoption pattern).

## Purpose

Today the HTTP gate authenticates endpoints and tokens
(gateway.py:1938-1959; auth.py:44-104), but **promotion records carry
unauthenticated principal STRINGS**. The adversarial probe I stands: a
revoked capability was resurrected via public API transitions on stale
evidence with `principal: "human:attacker"`, no authentication
(experiments/adversarial/REPORT.md:37, BYPASSED). The store never validates
`authority.principal` — `_require_authorizing_evidence`
(registry/store.py:490-572) checks evidence existence, digest, binding and
pass-verdict, never the decider's identity. The promotion-record contract
*asserts* "every authorize/revoke transition names the policy or principal
that decided it" (contracts/schemas/promotion-record.json:5) but nothing
enforces it. Compounding this, the deployed pilot's single shared token maps
every producer to full admin (`shared-token` → role `admin`,
gateway.py:1990-1992), and any admin can mint further admins via
`issue_token` (gateway.py:1018-1041) — admin-mints-admin.

This design binds every promotion record to a verifiable credential,
constrains admin-role issuance, makes principal revocation effective at the
store gate, and migrates the existing TokenStore without breaking the
1,195-test suite or the E-series experiment paths.

## Requirements (numbered, testable)

- **AUTH-1 (registry gate).** When a principal verifier is configured,
  `CapabilityRegistry.update_authority` (store.py:367-459) refuses any
  record whose `authority` lacks a verifiable credential binding. Refusal is
  a typed `ValueError` naming the defect; nothing is appended (the existing
  refusal discipline: store.py:521-524, 545-551). The gate fires for ALL
  event types, not just authorize.
- **AUTH-2 (verifier independence).** Verification is recomputed from a
  pinned trust anchor (issuer public key or issuer-declared key set), never
  from any client-claimed field. A record signed by an unknown key is
  refused "unrecognized principal", mirroring the REPORT.md:94-96 fix list
  (signatures or trusted-promoter allowlist).
- **AUTH-3 (admin scope).** `issue_token` with role `admin` is accepted only
  when the authenticated actor's principal id appears on
  `VERGE_ADMIN_ALLOWLIST` (env, comma-separated; fail-closed default: empty
  list → admin issuance refused everywhere). Non-admin roles keep today's
  rule (any admin actor, gateway.py:1026-1030). The bootstrap path is a
  named allowlisted seed principal — NOT the shared token.
- **AUTH-4 (revocation).** Revoking a principal (TokenStore.revoke,
  auth.py:87-95; passport RevokePassport, proto/passport_issuance.proto:26)
  makes their FUTURE promotion appends fail AUTH-1 immediately. PAST records
  stand unchanged (append-only, D-010); the ledger surface can enumerate
  records minted by a revoked principal (audit query, no new file format).
- **AUTH-5 (fail-closed default, hermetic preserved).** No verifier
  configured → the registry stays in today's legacy-accept mode (the
  `require_evaluation_cards` pilot-flag pattern, D-017; DECISION_LOG.md
  stores the precedent). The production gateway wiring ALWAYS configures a
  verifier (machines sign with the platform key). A configured-but-unavailable
  issuer is a refusal at append time, never a silent accept.
- **AUTH-6 (contract).** `verge.promotion-record` bumps to
  `1.1.0-alpha.1`: `authority` gains optional `principal_id` and
  `credential` fields (today `additionalProperties: false`,
  promotion-record.json:109 — so this is a versioned change per the manifest
  compatibility rules, R-06). New golden valid+invalid pairs ship in the
  same commit (the CDD completeness test derives from the directory and
  cannot silently skip them, EVIDENCE_REGISTER row 45).
- **AUTH-7 (probe-I reproduction).** Red-first: the forged_evidence.py
  attack sequence (reactivate→qualify→authorize, principal `human:attacker`,
  REPORT.md:37) is refused end-to-end with a verifier wired. This is the
  acceptance test for the whole design.

## Design

### Two credential models, compared honestly

**(a) Adapter over agent-passport (Go, /Users/jkershaw/Documents/agent-passport).**
agent-passport issues signed, scoped, time-bound, revocable credentials:
SHA-256-canonical payload signing, TTL bounds (300 s min / 30 d max),
graduated trust, one-active-per-agent, policy-version-at-issuance
(agent-passport README:15-38). Its own architecture explicitly splits
issuance from enforcement: "the passport carries the scope; the runtime
decides whether a request matches it" (README:93) — VERGE is the consuming
runtime. The `CredentialStoreClient` interface (Sign/Verify,
README:66-69) is the exact seam we need, and the Passport message carries
`public_key_pem` + `signature` (passport_issuance.proto:32-38) so
**verification can be local against a pinned key**, no network call per
promotion append. Costs: a second service to deploy and keep alive for
issuance; SPIFFE-bootstrapping context that VERGE does not have (we
bootstrap from TokenStore-issued tokens); a Go/gRPC dependency on the
pilot's single-pod topology.

**(b) Minimal internal key model.** Extend TokenStore with an Ed25519 key
pair per principal plus a registry-pinned trust anchor; sign the promotion
record body; registry verifies. Zero deployment cost, fully hermetic — but
it re-invents signing/TTL/revocation/one-active semantics that
agent-passport already ships, violating the reuse non-negotiable
(AGENTS.md:16-17) for anything beyond the hermetic default.

**Recommendation: (a), split by deployment mode — the D-002 pattern.**
The promotion-record *fields* are identical in both modes, so the models are
interchangeable behind one seam:

- `PrincipalVerifier` protocol (new, `src/verge/identity.py`):
  `verify(record: dict) -> PrincipalDecision` — injected into
  `CapabilityRegistry` (store.py:118-150 constructor seam, alongside the
  injected ledger, store.py:145-150) and called at the top of
  `update_authority`. Per D-009 the engine imports nothing about identity.
- Hermetic default: `SignedLocalVerifier` — an internal Ed25519 signer over
  the canonical record body (verge.hashing already provides canonical JSON).
  This is the JSONL-chain-equivalent stand-in for agent-passport (explicit
  D-002 precedent, DECISION_LOG.md:17-24), replaced by the passport adapter
  when the service exists. Its keys live under the tokens root. It backs the
  platform (machine) principal.
- Deployment mode: `PassportVerifier` — verifies the passport signature
  locally against the pinned issuer key carried in the passport
  (passport_issuance.proto:7), checks status/expiry via the are-foundation
  REST BFF `/v1/passports:verify` (agent-passport/api/openapi.yaml:219-262)
  or the gRPC service (proto, :9094) at *issuance/ renewal boundaries* only,
  so a down passport service degrades to expiry-time local verification —
  fail-closed at AUTH-1's append gate, never at read time.

**Known defect to fix on the way (contradiction found):** the existing
`PassportClient.verify_agent` (integrations.py:221-256) POSTs
`{"credential": <str>}` to `http://localhost:8081/api/v1/verify` — a path
and shape that matches NEITHER real surface (gRPC
`VerifyPassport(passport_id, signature, payload)`, proto:22-23; REST
`/v1/passports:verify` with `{agent_id, passport_id}`, openapi.yaml:238-241).
`verify_agent` cannot succeed against any deployed agent-passport today.
The adapter design replaces this client against the pinned openapi.yaml
revision (the same pinning discipline as the cascade proto drift note,
INTEGRATION_MATRIX.md:59).

### Two principal classes

- **Machine principal** (`policy:…`, `svc:…`): engine-generated
  qualify/authorize/reactivate records (engine.py:590-622). Wiring stamps
  the platform credential at build time — the engine's `principal` argument
  (engine.py:97,120) is extended by wiring to a credential-carrying identity
  object, invisible to engine logic.
- **Human principal** (`human:…`): the admin-facing tools
  (`authorize_capability`, `revoke_capability`, gateway.py:1043-1273) stamp
  the AUTHENTICATED principal + their credential. This is where "the
  authenticated principal is recorded" (D-020, EVIDENCE row 42) becomes
  "the principal is VERIFIABLE".

### Promotion-record contract v1.1.0-alpha.1

```
"authority": {
  "principal":   <unchanged, e.g. "human:alice" | "policy:default@1">,
  "method":      <unchanged enum: policy-automatic | human-approval>,
  "principal_id": "string  — stable identifier of the credential subject",
  "credential": {
    "credential_id": "issuer-scoped id",
    "key_id":        "pinned trust-anchor key that verifies",
    "signature":     "hex signature over signed_digest",
    "signed_digest": "digest_json(record body minus authority.credential)",
    "expires_at":    "RFC3339; verifier refuses expired credentials"
  }
}
```

`record_id` continues to digest the whole body (store.py:381-387), so the
credential rides inside the content-addressed record. The win over today:
a full-chain rewriter (attack B2/B3, REPORT.md:29-30) can recompute chain
hashes and record ids but **cannot forge the principal signature**, so
replayed history fails AUTH-2 — the first real defense against the B-series
that pre-dates ARE anchoring. Old records (no new fields) replay untouched:
`HashChainLedger.verify` recomputes over whatever fields exist
(ledger/chain.py:166-173).

### TokenStore migration

`TokenStore` (auth.py:44-104) remains the local identity store. Migration
seams, in order:

1. **gateway `_get_principal`** (gateway.py:1971-1993) — today returns
   `{principal, role, tenant}`; extended to attach the credential binding
   for TokenStore-verified and allowlisted actors. The shared-token fallback
   (gateway.py:1990-1992) is retained for one migration window, then
   removed (pilot seed becomes a named allowlisted principal — AUTH-3).
2. **Tool handlers** `authorize_capability`/`revoke_capability`
   (gateway.py:1248-1252, 1119-1123) stamp `principal_id`+`credential`
   into the record they build. `issue_token` (gateway.py:1018-1041) gains
   the AUTH-3 allowlist check.
3. **Registry** — verifier injection at the existing seam (store.py:118-150)
   and the AUTH-1 gate at the top of `update_authority`.
4. **wiring.build_engine** (wiring.py:113-268) — resolves the platform key
   material and constructs the machine credential; experiments that call
   `build_engine` (experiments/e1_real/run.py:29,36) get legacy-accept
   semantics unless they opt in (AUTH-5), preserving the E-series paths.

### Test impact (e13/e1-real-style analysis)

- Known-family flows must stay byte-identical — the D-020 discipline
  (EVIDENCE row 42) is the template: engine records change only by
  ADDITIVE `authority` fields; consumers reading `event_type`/`to_status`
  (store.py:340-343, engine.py:170-192) are indifferent to them.
- Hand-built promotion records in tests (test_engine.py:385,
  test_capability_journeys.py:110 use `human:test`/`human:cbt` principals)
  remain green in legacy-accept mode. Strict-mode behavior is NEW
  red-first tests only — no existing test is edited. This is exactly how
  `require_evaluation_cards` shipped (D-017; test_evaluation_card_adoption).
- Ledger-reading tests that count records (test_gateway_mutation_lock.py:
  148-155) are unaffected: fields are additive, counts unchanged.
- CDD: two new golden pairs (credential present-valid /
  credential present-invalid) — the completeness test goes red first
  without them (EVIDENCE row 45 pattern).
- The governed-ai-platform onboarding runner (DEPLOYMENT.md:22-29) changes
  once more: its authorize step's principal must be provisioned through the
  new issuance path — an operational note, not a code path here.

## Reuse map

| Component | Class (INTEGRATION_MATRIX.md rows) | Use |
|---|---|---|
| agent-passport (local checkout) | new row — REUSE-ADAPTER | issuance/signing/revocation/TTL semantics; local verification against the passport-carried public key (README:66-69, proto:32-38) |
| earned-authority-kit | ADAPTER (L7 row) | reference ONLY here: qualification→grant→revoke shapes inform AUTH-3/4 semantics; no code reuse in this design |
| verge.auth.TokenStore | existing | stays the local identity store + migration vehicle |
| gcl-oss | ADAPTER (L6/L7) | not used — signed-expiry-bounded proposals overlap but VERGE's records are authority transitions, not proposals |
| are-immutable-ledger | REUSE-DIRECT | unchanged by this doc (see DESIGN_MULTIWRITER_LEDGER.md) — signatures complement, not replace, anchoring |

## Integration seams

- `CapabilityRegistry.__init__` verifier kwarg (store.py:118-150).
- `update_authority` pre-append gate (before store.py:445).
- gateway `_get_principal` (gateway.py:1971-1993) and the two authority
  tool bodies (gateway.py:1043-1273).
- `wiring.build_engine` (wiring.py:230-268) — machine credential.
- contracts: promotion-record.json version bump + goldens.
- The D-009 engine seam is untouched: no identity imports inside
  engine/engine.py; `verge.identity` is wiring-level.

## Test strategy

Red-first, per docs/acceptance.md:

1. AUTH-7 probe-I reproduction (the acceptance test).
2. AUTH-1: unsigned human-approval record + strict verifier → typed refusal,
   ledger length unchanged.
3. AUTH-2: unknown key → "unrecognized principal"; expired credential →
   refusal.
4. AUTH-3: off-allowlist admin issuing admin → refused, nothing written;
   on-allowlist admin issuing consumer → issued (parity with
   gateway.py:1026-1030 behavior for non-admin roles).
5. AUTH-4: revoke principal → their token's next authorize → refused;
   ledger enumeration returns their prior records.
6. AUTH-5: no verifier → today's behavior byte-identical (the
   test_capability_authorization_mcp.py suite runs green unmodified).
7. AUTH-6: CDD goldens red-first.
8. Machine-principal e13/e1-real-style: one experiment path
   (`experiments/e1_real/run.py` shape) run with strict wiring to prove the
   E-series insulation claim, evidence-linked.

## Phased rollout

- **Phase 1 — contract + registry gate (verifier optional).** All
  AUTH-1/2/5/6 mechanics; default remains legacy-accept. Suite green.
- **Phase 2 — gateway + machine credentials.** `_get_principal` carries the
  binding; authority tools stamp it; wiring mints the platform key;
  PassportVerifier replaces the broken PassportClient wire contract.
  Pilot wiring flips to strict.
- **Phase 3 — admin allowlist + principal revocation ops.** AUTH-3/4;
  pilot seed migrated off the shared token; DEPLOYMENT.md blocker 3
  (DEPLOYMENT.md:124-125) closed for the gateway surface.

Each phase lands with the full five-part matrix green and an
EVIDENCE_REGISTER row.

## Reversal conditions

- If verifier injection forces identity imports into the engine (a D-009
  violation), revert Phase 2 and redesign the wiring stamp.
- If strict mode's availability cost (issuer down ⇒ no authorize/revoke)
  is operationally unacceptable and the local-verification fallback proves
  unsound under key rotation, revert to legacy-accept for the affected
  deployment and re-scope — the contract fields are additive and old
  records never strand.
- If the pilot cannot migrate off the shared token within one window,
  extend the window once, explicitly, in DECISION_LOG; a second extension
  means the design's ops story is wrong — stop.

## Honest scope notes

- Does NOT close R-15 fabrication: a fresh, digest-consistent,
  correctly-SIGNED evidence record minted by a compromised principal still
  passes `_require_authorizing_evidence` (RISK_REGISTER.md:12 keeps its
  open status). Authentication of deciders ≠ provenance of evidence.
- Does NOT make the JSONL chain tamper-evident against OS-level rewriters
  (chain.py:18-22; attacks B/B2/B3) — signatures make *forged principals*
  detectable on replay; full tamper evidence stays ARE anchoring
  (DESIGN_MULTIWRITER_LEDGER.md).
- Does NOT retro-sign existing ledger history; old records stay
  unsigned and replay as legacy.
- Does NOT enforce tenant isolation (DEPLOYMENT.md:122-123, blocker 2);
  AUTH-3 constrains who may decide, not what they may decide about.
- Does NOT make a revoked principal's PAST authorizations unwind — a
  capability they authorized stays authorized until separately revoked
  (governance workflow; a candidate for the authorize-policy grammar).
