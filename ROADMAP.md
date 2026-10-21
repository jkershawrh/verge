# VERGE Roadmap

Position marker: **Phase 5b (real-model experiments) in flight — 5a complete: H0 validated with real models at frontier tier; tier curve + transfers on disk.**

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

## Phase 4 — Controlled evolution

Graph rewrites + equality-saturation-style optimization; benchmark-guided
selection; multiple retained implementations per family (Pareto); duplicate
detection at scale (E3); drift/requalification orchestration (E7 full);
live cascade-compression service wiring; llm-d-sc custom taxonomy lane.

## Phase 5 — Research evaluation

Full E1–E8 on real-model backends behind an authorized budget; independent
verification agents; adversarial validation rounds; external reproduction
package.

## Stop conditions

Per charter §11 — acceptance met / budget exhausted / two consecutive
non-improving rounds / safety invariant failure / insufficient verification
confidence.
