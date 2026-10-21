# VERGE Risk Register

| ID | Risk | Likelihood | Impact | Mitigation | Status |
|---|---|---|---|---|---|
| R-01 | Simulated backends overstate "cross-model" claims | certain if unaddressed | high | Every trace labels `model.kind`; experiments claim mechanism only; real-model runs gated on authorized budget | open, mitigated by labeling |
| R-02 | Empirical verification mistaken for proof | medium | high | `claim_scope` mandatory in evidence contract; rubric forbids averaging statuses; docs/acceptance normative | open, mitigated by contract |
| R-03 | Canonicalization too weak for equivalence claims (alpha-renaming only; no commutative reordering) | certain (by design) | medium | Documented in ir module; E1 measures structural-identity AND behavioral-equivalence separately; equality saturation is Phase 4 | accepted for MVP |
| R-04 | Concurrent agent integration breaks interfaces | medium | medium | Frozen dict-shaped APIs + contract validation at every seam; principal integrates and re-runs all suites; disjoint path ownership | open |
| R-05 | Python interpreter too slow for perf claims | medium | low (MVP) | Cost model measures and reports execution time honestly; WASM/native backend is a Phase 4 decision with measured justification | accepted for MVP |
| R-06 | Contract churn (alpha stability) breaks stored artifacts | medium | medium | Content-addressed storage keyed by digest; breaking changes require contract major version + migration note (manifest compatibility rules) | open |
| R-07 | Local JSONL ledger mistaken for production-grade immutability | medium | high | Documented as pattern stand-in; tamper detection tested; are-immutable-ledger is the pinned production target | open, mitigated by docs |
| R-08 | Registry poisoning via malicious candidate graphs | low (no untrusted input in MVP) | high | Sandbox forbids io/eval by construction (enforced by test); permissions contract const-locks side_effects; verification gates before admission | open, mitigated by design |
| R-09 | Cascade label pinning blocks task classification | medium | low | VERGE integrates as domain consumer (CascadeAgent), not through the 4-label classifier; llm-d-sc custom taxonomy is the Phase 2+ path | mitigated by D-004 |
| R-10 | Unlicensed ecosystem code copied into VERGE | low | legal | Owner grant 2026-10-21 covers jkershawrh repos (DECISION_LOG D-006); rhpds/launchpad excluded; Apache-2.0 repos fine | closed |
| R-11 | Evaluation-set contamination (held-out split reuse) | medium | high | Held-out generated with different seed, never used during evolution; dataset digests frozen in manifests before runs | open, mitigated by EDD |
| R-12 | Budget exhaustion before acceptance criteria | medium | medium | Stop conditions defined (AGENTS.md); artifacts + evidence preserved at every milestone; smallest-next-action documented if blocked | open |
