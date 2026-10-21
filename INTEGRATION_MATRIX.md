# VERGE Integration Matrix

Verified inventory of the existing ecosystem, from direct source inspection
(Phase 0 reconnaissance, 2026-10-21). Three parallel read-only recon passes
covered 13 repositories; the primary foundation (cascade-compression
production-proof) was inspected directly. Nothing in this matrix rests on
README claims alone.

## Provenance pins (inspected working copies)

| Local directory | Upstream remote | HEAD | Dirty files |
|---|---|---|---|
| `cascade-compression` | github.com/jkershawrh/cascade-production-proof (private) | `acafdb5` | 0 |
| `cascade-compression-oss` | github.com/jkershawrh/cascade-compression (public) | `3efd16e` | 11 |
| `llm-d-semantic-classifier` | github.com/llm-d-incubation/llm-d-semantic-classifier | `3db8454` | 0 |
| `agentic-memory-cascade` | github.com/jkershawrh/agentic-memory-cascade | `e51d1b0` | 0 |
| `shared-enterprise-memory` | github.com/jkershawrh/shared-enterprise-memory | cloned 2026-10-21 | 0 |
| `multi-agent-quickstart` | github.com/jkershawrh/multi-agent-quickstart | `fd6affb` | 0 |
| `earned-authority-kit` | github.com/jkershawrh/earned-authority-kit | `5cf875c` | 20 |
| `agent-promotion` | github.com/jkershawrh/agent-promotion | `0a9009b` | 0 |
| `governed-cognitive-loop` | github.com/jkershawrh/governed-cognitive-loop | `a8ae67e` | 3 |
| `gcl-oss` | github.com/jkershawrh/gcl-oss | `7c7c908` | 11 |
| `are-immutable-ledger` | github.com/jkershawrh/are-immutable-ledger | `23e45c6` | 11 |
| `llm-d-fleet` | github.com/jkershawrh/llm-d-fleet | `7bd0885` | 0 |
| `cost-aware-inference-demo` | github.com/jkershawrh/cost-aware-inference-demo | `36cdb21` | 36 |
| `launchpad` | github.com/rhpds/launchpad (fork, +553 commits) | `7a02638c` | 357 |

## Reuse classification per VERGE layer

| Repo | L-layer | Classification | What VERGE reuses | Cost |
|---|---|---|---|---|
| cascade-compression-oss | L2 | **REUSE-DIRECT** | Signal/Decision/CascadeAgent protocol; pipeline stage semantics; fail-open safety; promotion thresholds; contract family (signal, decision, agent-promotion, value-evidence) | MED |
| llm-d-semantic-classifier | L2 | **REUSE-DIRECT** (Phase 2+) | Ranked semantic signals with revision provenance; custom task taxonomy via `LLM_D_SC_CLASSIFIER` | LOW |
| are-immutable-ledger | L7/L9 | **REUSE-DIRECT** (Phase 4+) | Immutable evidence substrate: hash-chained entries, proof receipts, correlation. MVP uses a local hash-chain JSONL implementing the same pattern | LOW |
| earned-authority-kit | L7 | **ADAPTER** (owner-authorized) | Qualification→grant→revoke→requalify lifecycle semantics; BDD scenario shapes 001–037; windowed grants, mutation fences, independent readback | MED |
| agent-promotion | L7 | **ADAPTER** (owner-authorized) | Tier-threshold policy engine shape; instant-demotion-on-falsified-action; ratification queue concept | LOW |
| gcl-oss | L6/L7 | **ADAPTER** | Evidence-admission, freshness, digest-binding, falsification-gate, signed expiry-bounded proposals (Phase 3+) | LOW |
| agentic-memory-cascade | L9 | **ADAPTER** | Session→memory→recall seam; memory-record content-hash/strength model (advisory) | MED |
| shared-enterprise-memory | L9 | **ADAPTER** | Ledger-as-source-of-truth + rebuildable projections pattern (adopted in verge.registry); supersession-with-history; dissent preservation | MED |
| multi-agent-quickstart | L4 | **ADAPTER** (Phase 3+) | A2A delegation seams, per-stage latency/token accounting, correlation IDs, live-vs-rehearsal source_state discipline | MED |
| governed-cognitive-loop | L7 | REFERENCE-ONLY | Signed expiry-bounded advisory DecisionPackage pattern; duplicated by gcl-oss | — |
| llm-d-fleet | L4/econ | REFERENCE-ONLY | `pkg/cost` economics model seeds (UsageRecord, CostLineItem, SavingsProjection); exact-model qualification pattern | — |
| cost-aware-inference-demo | econ | REFERENCE-ONLY | `qualification-evidence/v1` + cost-proxy-with-visible-assumptions discipline | — |
| launchpad | — | REFERENCE-ONLY | Evidence-receipt + fail-closed certification gate discipline. Upstream rhpds code — not reused | — |

## Licensing

- **Apache-2.0 (LICENSE present):** cascade-compression-oss, llm-d-semantic-classifier, are-immutable-ledger, gcl-oss, agentic-memory-cascade, llm-d-fleet, shared-enterprise-memory.
- **No LICENSE file:** earned-authority-kit, agent-promotion, governed-cognitive-loop, cost-aware-inference-demo. **Owner grant 2026-10-21: all jkershawrh repositories are authorized for reuse in VERGE** (recorded in DECISION_LOG.md). agent-promotion *claims* Apache-2.0 without a LICENSE file.
- **External upstream:** launchpad is a fork of rhpds/launchpad (Red Hat internal) — treated as reference-only, no code reuse. llm-d-semantic-classifier is upstream llm-d-incubation, Apache-2.0.

## Contract compatibility

| Boundary | Status |
|---|---|
| `cascade.signal` 1.0.0 ↔ `verge.task` | Mapped: task_type→signal_type, priority→severity, input→content. Adapter preserves fail-open semantics (high/critical never suppressed) |
| `cascade.agent-promotion` 1.0.0 ↔ `verge.promotion-record` | Aligned field shape (event_type/from/to/evidence/reason) extended with policy principal + capability statuses |
| `cascade.decision` 1.0.0 | Consumed read-only by the L2 adapter |
| llm-d-sc proto | **Known drift**: Cascade-pinned proto carries `context_completeness` absent from upstream — any future direct llm-d-sc integration must pin the revision explicitly |
| EAK wire contracts `0.1.0-draft.1` | Unpublished, closed-enum — semantics mined, not bound |
| gcl-oss `v1alpha1` schemas | Candidate future L6/L7 adapter target; not bound in MVP |

## Duplicate responsibilities in the ecosystem (do not consolidate)

Per the VERGE principle of independent components connected by explicit
contracts, duplicates are documented, not merged:

1. Promotion/authority models: earned-authority-kit (capability-scoped,
   fixture-bound) vs agent-promotion (agent-tier-scoped, in-memory).
2. Governance kernels: governed-cognitive-loop (fleet-bound) vs gcl-oss
   (portable, proposal-only).
3. llm-d-sc clients: three independent margin-gating clients (Cascade,
   cost-aware-demo, llm-d-fleet).
4. Evidence frameworks: EVIDENCE_MATRIX/claim_registry/proof.json families.
5. Memory event taxonomies: amc `memory-event.json` (schema-only, unused by
   code) vs sem `MemoryEventV1` (enforced in Rust).

## Missing capabilities (confirmed gaps VERGE must build)

1. **Content-addressed capability registry** — nothing in the ecosystem
   stores or resolves capabilities by content hash (only per-call
   `arguments_sha256` in multi-agent-quickstart).
2. **Durable trace persistence** — amc is in-process; maq history is
   browser-local; sem needs the ledger writer.
3. **Cross-model reuse without re-reasoning** — no mechanism exists.
4. **Total cost per verified task** — no repo prices compilation,
   verification, registry lookup, and verification-gated execution.
5. **Capability-scoped qualification gate** — EAK is fixture-bound;
   agent-promotion is agent-tier-scoped; gcl-oss never qualifies.
6. **Deployment activation ownership** — every governance component
   explicitly refuses execution; nothing owns activation.
7. **Task-type classification lane** — Cascade labels are hard-pinned to 4
   actionability labels; VERGE integrates as a domain consumer
   (CascadeAgent protocol) rather than modifying Cascade semantics.

## Security boundaries honored

- Cascade fail-open safety preserved: high/critical severity never
  suppressed; agent exceptions skip the agent, never the signal.
- ARE ledger: role verified to lack UPDATE/DELETE at startup (production
  target); MVP JSONL chain is append-only by construction.
- VERGE MVP runtime: pure op registry, no eval/exec/import/io — enforced by
  test.
- Verification and authorization are structurally separate modules;
  authorization requires existing passing evidence but is decided by policy.

## Test & evidence maturity (from recon)

| Repo | Tests | Evidence artifacts |
|---|---|---|
| cascade-compression-oss | 938 pytest functions | evidence register, frozen holdout, staging pipeline, benchmarks |
| cascade-compression (proof) | make-gated suites | local-evidence/, classifier ground-truth JSONL |
| earned-authority-kit | ~354 functions + 37 BDD scenarios | ~250 report artifacts, red/green logs |
| are-immutable-ledger | 55 Rust + gateway tests | 146/146 evidence matrix, perf benchmarks |
| governed-cognitive-loop | ~334 functions | benchmark docs (raw artifacts not committed) |
| gcl-oss | ~102 functions | Oberon qualification records |
| agent-promotion | ~172 functions | none committed |
| shared-enterprise-memory | 53 tests | 35-claim evidence matrix (18 fixture-tested, 17 red), NO-GO 30/100 |
| multi-agent-quickstart | 103 functions | claim registry w/ live-run latencies |
| agentic-memory-cascade | 6 functions | proof.json (control 0/3, treatment 3/3) |
| llm-d-fleet | 574 Go + Rust tests | qualification report, scaling methodology |
