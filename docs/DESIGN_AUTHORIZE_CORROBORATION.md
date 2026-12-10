# DESIGN — Corroboration ladder at the authorize step (closes the R-20 residual)

Status: PROPOSAL (design only — no implementation in this document).
Owner: principal. Closes the "admin is the trust anchor" residual of R-20
(RISK_REGISTER.md:24; EVIDENCE_REGISTER row 42). Extends D-020
(DECISION_LOG.md:279-299) whose reversal conditions explicitly name this
work: "principal authentication (R-16) plus a consensus/adjudication tier at
the authorize step could make a policy-scoped automatic path sound again".
Depends on: DESIGN_PRINCIPAL_AUTHN.md Phase 2 (machine credentials) for the
automatic rung; the D-009 engine seam for runner reuse.

## Purpose

An oracle-less novel-type capability is held at `qualified`
(engine.py:450-473, `_AUTHORIZATION_HELD_REASON` at engine.py:50-59) because
only submitter-declared acceptance evidence remains. The second step —
`authorize_capability` (gateway.py:1149-1273) — enforces every store
invariant and records the authenticated principal as `human-approval`
(EVIDENCE row 42), but **the admin is the sole trust anchor for the
submitter's claim**: no independent signal corroborates that the graph
computes what the acceptance pair says it does. This design turns that
single-anchor decision into an explicit ladder of corroborations with a
policy grammar, while keeping the precision-first bias measured in E12.

Out of scope (stated up front): formal proof (AGENTS.md:18-20 forbids the
confusion); the adversarial-catalogue arms race (R-17 residual); making
revocation reasons influence promotion decisions (the other R-20 residual);
tenant-scope enforcement (DEPLOYMENT.md:122-123 — the registry is
single-tenant; this grammar decides authorized-vs-held, not who may call).

## Requirements (numbered, testable)

- **COR-1 (grammar as data).** The authorize decision is a pure function
  `authorize_policy(capability_context, corroboration) -> Decision` over a
  versioned policy id, declared in wiring and recorded in the promotion
  record's `evidence.policy_id`/`satisfied_gates`
  (promotion-record.json:48-55 — no contract change required by this
  design).
- **COR-2 (Guardian pre-authorize gate).** Before any authorize transition
  is offered, the authorization ACTION (capability digest, signature,
  evidence summary, corroboration profile, revocation history) is validated
  by Guardian via the real `/validate` contract
  ({allowed, reason, verdict_id, confidence} — integrations.py:141-144,
  188-201). `allowed=false` or Guardian unreachable ⇒ **the authorize step
  refuses** (the capability stays held). This is a deliberate fail-closed
  posture at THIS call site, differing from the documented fail-open
  default of `validate_action` (integrations.py:148-152,183-187): the
  runtime sandbox is the hard gate for *execution*, but Guardian IS the
  policy gate for *authority* — there is nothing else behind it.
- **COR-3 (consensus rung).** A `consensus` corroboration passes when ≥2
  INDEPENDENT proposers re-derived solutions for the same task signature
  and behaviorally agree with the candidate graph on the unseen
  adversarial+seeded probe set (probe construction and pairwise rule from
  the E12 machinery: experiments/e12_consensus/run.py:90-98 probes,
  125-146 comparison). Zero disagreements tolerated within the admitted
  set. Note the deliberate strictening: E12's measured rule was 2-party
  agreement (one proposer agreeing with ≥1 other, result.json:2), and its
  precision was measured for THAT rule; requiring candidate + 2 proposers
  buys margin at further recall cost and is a design choice, not an
  E12-measured guarantee. Results are recorded as evidence records and
  named in `satisfied_gates`.
- **COR-4 (cascade-memory rung is advisory-only in v1).** The
  CascadeMemoryOracle (src/verge/oracle.py:39-90; `verify` at
  oracle.py:92-162, constructed over the `CascadeRecall` protocol,
  oracle.py:31-37; unwired by default, ARCHITECTURE.md:87) may be
  CONSULTED and its verdict recorded, but it can never be load-bearing for
  authorization in v1. Activation to
  corroborating status requires a passing shadow-validation study (EDD:
  thresholds frozen before evaluation, docs/acceptance.md:12-15).
- **COR-5 (human rung preserved).** Admin human-approval remains a
  sufficient rung under COR-2 (this is today's behavior, now Guardian-gated)
  and remains MANDATORY for high-stakes classes.
- **COR-6 (honest meters).** Every consensus adjudication meters its real
  model calls into the cost ledger; held/refused paths report
  `1 + repairs + n_proposer_calls` (the row-44 refusal-accounting
  discipline, EVIDENCE_REGISTER row 64).
- **COR-7 (method honesty).** Policy-scoped automatic authorize records
  (R3 below) carry `method: "policy-automatic"` with the machine principal
  from DESIGN_PRINCIPAL_AUTHN.md — never `human-approval`.

## Design

### The four rungs

**(a) E12-style multi-proposer consensus (machine corroboration).**
Re-use the runner machinery through the engine seam, not a new verifier:

- Proposers: injected backend list (wiring already constructs backends;
  the D-009 pattern — the adjudicator takes callables, imports nothing).
- Probes: `adversarial_cases` + `generate_cases` over the task's schema —
  the identical generators the engine's property tier uses
  (wiring.py:171-190; e12 probe construction at
  experiments/e12_consensus/run.py:90-98). The candidate graph and each
  proposer graph execute through the injected executor.
- Agreement: behavioral equality of outputs across the probe set
  (e12 run.py:125-146 pairwise rule, applied candidate-vs-proposer).

Honest limits, quantified (EVIDENCE row 37;
experiments/e12_consensus/results/run-1/result.json:2-12): n=20 tasks,
3 real proposers — **consensus precision 1.0 (5/5), zero false agreements,
coverage 5/20 (25%)**; solo baselines claude 7/20, granite 4/20,
qwen 4/20. Precision 1.0 is a point estimate on a SMALL sample, not a
bound. Consequences the design accepts explicitly:

- This rung is **precision-first, low-recall**: it will authorize the
  clear cases and correctly leave the rest held for humans. The grammar
  treats "no consensus" as NOT corroborated, never as evidence of
  badness — and never as evidence of goodness either (absence of
  agreement is silence).
- Proposer correlation (shared training data, temperature-0 quirks) means
  consensus is empirical corroboration, never proof; a two-proposer
  collusion or correlated error is the rung's known blind spot.
- Cost: up to n real model calls per adjudication (E9 pooling
  demonstrated the frontier-minimization pattern — 5/5 coverage with ONE
  frontier call, EVIDENCE row 33 — the adjudicator orders proposers
  cheap-first and stops at the first agreement).

**(b) Cascade-memory-oracle corroboration — circular-oracle risk.** The
oracle's own docstring states the risk: "this oracle is only as good as
Cascade's memory. If Cascade's rules are wrong, the oracle is wrong"
(oracle.py:19-23), with novel signals returning cannot-verify
(oracle.py:113-134) and disagreement returning no-consensus
(oracle.py:125-134). Mitigations are the roadmap's own row
(docs/PRODUCT_ROADMAP.md:295): **shadow validation** (Cascade's 5 %
re-check catches rule errors), **consensus oracle**, **human review for
high-stakes**. Design: v1 runs the oracle in shadow — it is queried at
authorize time, its verdict (including `basis`, `similar_count`,
`memory_digest` provenance, oracle.py:96-107) is recorded in the
promotion record, and its agreement/disagreement is counted in a study
register; it authorizes nothing. Promotion from advisory to corroborating
status is an EDD-gated decision: freeze the threshold (e.g. oracle-verdict
agreement with later-observed outcomes ≥ X on ≥ N adjudications) BEFORE
collecting (docs/acceptance.md EDD), then a DECISION_LOG entry flips it.
The roadmap's ">95% verification precision" (PRODUCT_ROADMAP.md:174) is a
TARGET — it is not evidence and this design does not cite it as one.

**(c) Guardian policy validation as the pre-authorize gate.** The new
Guardian client reads the real response contract (integrations.py:141-151)
after the previous code ignored live verdicts (the shape-mismatch history,
integrations.py:143-147). The authorize step builds an action document:

```
{action: "capability.authorize", target: <capability_id>,
 signature: {task_type, input_schema_digest, output_schema_digest},
 evidence: {kinds, verdicts, evidence_ids},
 corroboration: {consensus?: {...}, cascade_memory?: {...}},
 revocation_history: [event_types], tenant: <submitting tenant>}
```

Guardian policy per deployment encodes the grammar's stakes classes
(tenant classes, revocation-adjacency rules). Fail posture per COR-2:
fail-closed. Guardian's degraded mode note ("VERGE sandbox constraints
remain enforced", integrations.py:183-187) does not apply here: authorized
capabilities execute later THROUGH the sandbox, so an unreachable Guardian
at authorize time must hold, not wave through.

**(d) Admin human-approval — the final rung** (gateway.py:1149-1273,
D-020). Unchanged mechanically: legal-transition table, evidence gate,
blacklist, idempotency (store.py:367-476; gateway.py:1206-1228).

### The policy grammar (authorize_policy@1)

| Rule | Context | Required corroboration | Outcome |
|---|---|---|---|
| R1 | oracle present (differential ran) | none — engine policy-automatic path unchanged | byte-identical to today (D-020 scope, EVIDENCE row 42) |
| R2 | oracle-less, standard stakes | Guardian=allow **AND** human-approval | authorized; `satisfied_gates: [guardian, human-approval]` |
| R3 | oracle-less, standard stakes, consensus pass (COR-3) | Guardian=allow **AND** consensus | authorized, `method: policy-automatic`, machine principal; **requires DESIGN_PRINCIPAL_AUTHN Phase 2** — until then shadow-only: results recorded, authorization still requires R2 |
| R4 | prior permanent revocation of the content | never (blacklist enforcement, store.py:415-424, gateway.py:1206-1217) | refused — unchanged |
| R5 | high-stakes class (deployment policy: tenant or task-type list) | human-approval MANDATORY in every combination; consensus/oracle signals recorded for the reviewer but never substituting | authorized only via R2-with-recording |
| R6 | cascade-memory verdict | recorded as `cascade-memory:advisory` in satisfied_gates only | never load-bearing in v1 (COR-4) |

Notes:
- R2 tightens today's posture by adding Guardian (COR-2); R3 is the only
  NEW automatic path, and it is narrower than the pre-D-20 hole in two
  ways: it requires an independent machine corroboration with measured
  precision 1.0/zero-false-agreements (row 37), and it requires signed
  machine adjudication records (AUTH-bound), so forged
  `policy-automatic` strings die at the registry gate.
- Known-family E-series flows (R1) are untouched, preserving the
  "byte-identical" guarantee the hold shipped with (EVIDENCE row 42).

## Reuse map

| Component | Class (INTEGRATION_MATRIX.md) | Use |
|---|---|---|
| e12 runner machinery | in-repo experiment | probe construction + agreement rule, via injected callables (experiments/e12_consensus/run.py:90-98,125-146) |
| cascade-compression recall | REUSE-DIRECT (L2 row) | CascadeRecall interface (oracle.py:31-37,165-192 — wire contract already verified against the real service, `/recall` flat SignalInput) |
| guardian | integration (Rust) | `/validate` contract client (integrations.py:137-216) — no new client code |
| agent-passport | REUSE-ADAPTER | machine principals for R3 records (via DESIGN_PRINCIPAL_AUTHN.md) |
| earned-authority-kit | ADAPTER (L7 row) | reference for grant-scope/window semantics if R3 scopes later narrow per-tenant; no code reuse in v1 |
| agentic-memory-cascade | ADAPTER (L9) | not used — cascade-memory oracle path goes through the existing HttpCascadeRecall, not amc |

## Integration seams

- gateway `_authorize_capability` (gateway.py:1149-1273) — inserts the
  Guardian call and adjudicator before record construction; refusal text
  stays in the honest-notes register style.
- Registry untouched: `update_authority`'s evidence gate
  (store.py:490-572) still requires bound+passing property/differential
  evidence; consensus NEVER replaces `AUTHORIZING_EVIDENCE_KINDS`
  (store.py:68) — it corroborates the DECISION, not the evidence.
- `evidence.satisfied_gates` (promotion-record.json:52-55) carries the
  ladder result; corroboration detail lives in appended evidence records,
  so the record contract does not change (COR-1).
- The adjudicator is wiring-injected (D-009 pattern: no engine imports);
  `VERGE_ADJUDICATOR=off|shadow|enforce` mirrors the D-020 env-flag style
  resolved in wiring.py:87-110, engine reads no env.

## Test strategy

Red-first, per docs/acceptance.md:

1. COR-2: Guardian unreachable / `allowed=false` at authorize → capability
   stays `qualified`, ledger unchanged; contrast test proving
   `validate_action` keeps its documented fail-open (integrations.py:
   148-152) — the posture delta is intentional and pinned.
2. COR-3 positive: constant-graph attack (test_capability_authorization_
   mcp.py:89-116 stub shape) with two honest agreeing stub proposers →
   policy-automatic authorize; record carries machine principal + consensus
   in satisfied_gates.
3. COR-3 negative: proposers disagree (the e12 zero-coverage shape:
   consensus_admitted [] with a 'differ' pairwise verdict,
   result.json:88-105) → held; no consensus ⇒ silence, refusal text does
   NOT claim the capability is wrong.
4. COR-3 precision regression: a probe where candidate and one proposer
   agree on a WRONG output (a false-agreement construction) must NOT pass
   COR-3's zero-disagreement rule as specified — pin the rule reads
   disagreement among proposers too, not just vs-candidate.
5. COR-4: oracle consulted in shadow; disagreement recorded but
   authorization outcome unaffected; memory_digest provenance present
   (oracle.py:108-162).
6. COR-6: meters — adjudication LLM calls appear in the cost ledger and in
   refused paths (row-44 discipline).
7. R5: high-stakes class ignores consensus → human mandatory.
8. CBT: extend a capability journey (tests/integration/test_capability_
   journeys.py) through hold → shadow adjudication → R2 authorize.

## Phased rollout

- **Phase 1 — Guardian gate + grammar module.** COR-1/2; deployment-opted
  (Guardian absent ⇒ deployments that never configured it keep today's
  R2-without-Guardian until they set the flag — the flag is the trust
  decision, D-020 style).
- **Phase 2 — consensus adjudicator in shadow.** COR-3/6 run and record,
  authorize nothing; accumulate the precision/coverage ledger per
  deployment.
- **Phase 3 — cascade-memory shadow study.** COR-4; EDD-freeze then
  collect; a DECISION_LOG entry either promotes the rung or keeps it
  advisory forever (a negative result is retained per AGENTS.md:22).
- **Phase 4 — R3 activation.** Requires (i) DESIGN_PRINCIPAL_AUTHN.md
  Phase 2 shipped, (ii) zero measured false agreements in that
  deployment's shadow ledger, (iii) a DECISION_LOG entry recording the
  scope (standard stakes only).

## Reversal conditions

- One measured false agreement in a production shadow/adjudication ledger
  ⇒ R3 drops to advisory-only; grammar change, data-driven, recorded in
  DECISION_LOG.
- Guardian contract drift (the client's history warns this happens —
  integrations.py:143-147) ⇒ revert Phase 1 at that deployment.
- The shadow study fails its frozen threshold ⇒ COR-4 stays advisory
  permanently; cost of maintaining the oracle query path is re-justified
  or the rung is deleted.
- Consensus cost per adjudication exceeds the value of the capabilities it
  frees (metered, COR-6) ⇒ keep the ladder human-final everywhere.

## Honest scope notes

- Consensus is empirical corroboration, not correctness: n=20, two-tier
  truth in E12 (5 family tasks full-reference, 15 corpus tasks
  example-only — the weaker tier is flagged in the result's own scope
  line, result.json:2), precision is a point estimate; colluding or
  correlated proposers defeat the rung.
- The cascade-memory oracle cannot be validated from inside the loop it
  closes — shadow validation measures agreement-with-later-outcomes, which
  is the only in-system check, and it is weaker than independence.
- This design does not build tenant-scope enforcement; "high-stakes class"
  is a deployment policy declaration until blocker 2
  (DEPLOYMENT.md:122-123) closes.
- No formal proof is claimed anywhere in the ladder; `satisfied_gates`
  names what corroborated, never what was proven
  (AGENTS.md:18-20, R-02).
