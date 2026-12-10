# VERGE Roadmap

Position marker: **Phase 5b — opset v1.2 shipped, E13 v1.2 frontier measurement in flight. Real-model experiments complete. MCP server live.**

## Phase 0 — Repository reconnaissance — COMPLETE (2026-10-21)

13 repositories source-inspected; provenance pinned; reuse classification,
contract compatibility, gaps, duplicates, licensing recorded.
→ INTEGRATION_MATRIX.md

## Phase 1 — Architecture & experimental design — COMPLETE (2026-10-21)

Contracts frozen (8 schemas + golden examples); canonical hashing; contract
validation; rubric wired; architecture documented; hypotheses and experiment
protocols declared.
→ ARCHITECTURE.md, RESEARCH_HYPOTHESES.md, EXPERIMENTS.md, BENCHMARKS.md

## Phase 2 — Parallel prototype development — IN FLIGHT

| Workstream | Owner | Deliverable |
|---|---|---|
| IR + canonicalization + trace→graph compiler | Agent C | `verge.ir`, `verge.compiler` |
| Opset v1.0.0 + sandboxed interpreter | Agent E | `verge.runtime` |
| Capability registry + hash-chain ledger | Agent F | `verge.registry`, `verge.ledger` |
| Verification engine (static/property/differential/gates) | Agent D | `verge.verification` |
| Cascade L2 adapter | principal | `verge.cascade` |
| Simulated backends + economics | principal | `verge.backends`, `verge.economics` |
| BDD scenarios, EDD frozen cases, CBT journeys | principal | `tests/bdd`, `tests/examples`, `tests/integration` |

Exit criteria: all five rubric suites GREEN; independent review of the
integrated whole.

## Phase 3 — Integrated vertical slice (MVP acceptance)

Engine wiring L1→L9; experiments e1-sim, e2-selfcompile, e5-cumulative,
e6-economics, e7-revocation, e8-transfer executed with result manifests;
EVIDENCE_REGISTER updated claim-by-claim; iteration report per charter §13.

MVP acceptance (charter §9), each bound to evidence:
1. Two backends generate compatible candidate graphs (simulated — mechanism).
2. Capability from one backend reused by another.
3. Qualified graph executes with zero LLM regeneration.
4. Invalid interfaces rejected.
5. Failed verification prevents promotion.
6. Revoked capabilities cannot execute.
7. Experiments reproducible via recorded commands.
8. Held-out evaluation establishes behavioral correctness in-domain.
9. Total cost + latency measured against baselines.
10. All claims linked to on-disk evidence.

## Phase 4 — Controlled evolution — COMPLETE

- Graph rewrites + equality-saturation-style optimization (E4)
- Benchmark-guided selection; multiple retained implementations (Pareto)
- Duplicate detection via content hash (E3 mechanism)
- Adversarial validation: 24 probes, 8 vectors closed with regression pins
- Revocation classes (advisory/permanent) with content blacklisting (R-13)
- ARE ledger anchoring (R-07 closed — live-tested on Postgres-backed gRPC)
- Engine bounded repair (compile/verification feedback → re-solve)
- Adversarial case generation in verification (R-17 distribution gap closed)

## Phase 5a — Real-model validation — COMPLETE

- OllamaBackend + OpenAICompatBackend (endpoint-agnostic real-model transport)
- Oracle seam (task-level ground truth via wiring; no proposer-as-oracle)
- Tier curve: claude-haiku 5/5, granite3.3:8b 3/5, qwen2.5:7b 3/5 (complementary)
- Cross-model transfer: claude→qwen 50/50, granite→qwen 30/30, zero LLM
- Multi-proposer pooling: 5/5 coverage with ONE frontier call (E9)
- Consensus oracle: precision 1.0, zero false agreements (E12)
- Production repetition: 17.6M signals / 171 families (E11)
- Opset expressiveness: 2/15 → 4/15 with repair; ranked gap taxonomy (E10)

## Phase 5b — Opset expansion — IN FLIGHT

- Opset v1.2 shipped: per-op config chains, composed filter predicates,
  logic.case (84 red-first tests, zero regressions)
- Gateway & runtime hardening (2026-12-09 external audit): every route
  fail-closed authenticated, request-body caps, traversal/mutation-lock
  fixes (`f8871d9`); R-18 closed — operand caps + cumulative allocation
  budget, both measured adversarial blowups fail closed (`49ef1a9`)
- Authorization integrity (2026-12-10): oracle-less capabilities held at
  `qualified` with an admin-gated explicit authorize step (R-20 partially
  closed, F11 resurrect closed), evidence tamper detection at
  authorize-time, refusal-path cost accounting, bounded SaaS state,
  honest explanation/assumption surfaces (`9463357`, `c5386ca`)
- E13 coding-ladder difficulty frontier: v1.1 baseline complete (D1-only),
  v1.2 re-run measuring the envelope shift
- MCP server: JSON-RPC tools, fail-closed authn, persistent registry
- EnMaaS/GLM-5.3 backend: free fourth architecture family
- Pre-pilot deployment artifacts: Containerfile, OpenShift manifests (unapplied)

## Phase 6 — Expansion (planned)

- D4/D5 class: recursion, tostring, zip, group-by (v2 side-effect-class design)
- Independent-oracle verification requirements (R-15)
- Principal authentication (R-16)
- llm-d-sc semantic lane
- Folsom Gaudi tier (blocked on VPN + kubeconfig)

## Stop conditions

Per charter §11 — acceptance met / budget exhausted / two consecutive
non-improving rounds / safety invariant failure / insufficient verification
confidence.
