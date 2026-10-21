# VERGE Evidence Register

Every claim is bound to on-disk evidence. Claims without evidence links are
false by definition here. Red/amber/green: **green** = measured pass within
the stated scope; **red** = measured failure; **amber** = evidence missing.
Statuses are never averaged into a production claim.

## Current state (updated per milestone)

| # | Claim | Status | Scope | Evidence |
|---|---|---|---|---|
| 1 | Repository scaffold exists with the five-part rubric wired (TDD/BDD/EDD/CDD/CBT suite layout + quality-matrix runner) | GREEN | scaffold files | commit `ceff25c`; `rubric/score.py`; `docs/acceptance.md` |
| 2 | Eight versioned contracts (task, graph, capability, verification-evidence, promotion-record, execution-record, trace, experiment) with golden valid+invalid examples; manifest and disk agree | GREEN | contract files, structural | commit `16b2c18`; `tests/contracts/test_contracts.py` (17 tests) |
| 3 | Canonical JSON + SHA-256 content addressing is deterministic, insertion-order-independent, NaN-rejecting | GREEN | `verge.hashing` unit scope | `tests/unit/test_hashing.py` (9 tests), observed red→green |
| 4 | Contract validation rejects every golden invalid example and accepts every golden valid example | GREEN | golden example set only — not a claim about arbitrary inputs | `tests/contracts/test_contracts.py::TestGoldenExamples` (16 tests) |
| 5 | Red-first TDD was followed for the foundation layer | GREEN | this session's runs | first red run: 28 failed / 4 passed (recorded in session); final green: 32 passed; commit `16b2c18` |
| 6 | Integration inventory for 13 ecosystem repositories is source-verified | GREEN | recon reports, 2026-10-21 | `INTEGRATION_MATRIX.md` (provenance pins, reuse classes, gaps) |
| 7 | IR/canonicalization/compiler module (`verge.ir`, `verge.compiler`) | AMBER | — | Agent C in flight |
| 8 | Opset + sandboxed runtime (`verge.runtime`) | AMBER | — | Agent E in flight |
| 9 | Registry + hash-chain ledger (`verge.registry`, `verge.ledger`) | AMBER | — | Agent F in flight |
| 10 | Verification engine (`verge.verification`) | AMBER | — | Agent D in flight |
| 11 | L2 cascade adapter: task⇄signal mapping, domain agent, registry/generative lanes, real pipeline @3efd16e ≡ compat lane | GREEN | 10 unit tests; golden task only | `tests/unit/test_cascade_adapter.py`; commit `3109788` |
| 12 | Simulated backends (alpha/beta, 5 families, honest cost model) + cost ledger | GREEN | unit scope; mechanism not model-independence | `tests/unit/test_backends.py`, `tests/unit/test_economics.py`; commit `0252d7a` |
| 12b | Engine orchestration (routing, verify-before-admit, qualify→authorize, negative-evidence retention, cost phases) | GREEN | unit scope with STUB components — not yet the integrated slice | `tests/unit/test_engine.py` (10 tests, red→green) |
| 12c | EDD datasets frozen before any candidate measurement | GREEN | e1:50, e2:40, e5:60+30 held-out, e8:50 cases; digests in manifests | `experiments/*/dataset.jsonl`, `experiments/*/manifest.json` |
| 13 | E7 revocation/enforcement experiment | GREEN | registry-level enforcement only (no LLM, no engine execution path — that is BDD-scoped) | `experiments/e7_revocation/results/run-1/result.json` — 6/6 scenarios, 13/13 checks |
| 13b | Ledger-authoritative projection verification: tampered manifest cannot resurrect a revoked capability | GREEN | unit + E7 scenario `tampered-manifest` | `tests/unit/test_projection.py` (4 tests); commit pending |
| 14 | Five-part quality matrix passes (all five suites GREEN) | AMBER | — | BDD/EDD/CBT suites not yet populated |

## Standing honesty notes

- Claims 2–5 concern the foundation layer only. Nothing here yet establishes
  any part of H0.
- Simulated backends (when they exist) demonstrate mechanism, not
  model-independence (see RESEARCH_HYPOTHESES.md constraints).
- Test-passing ≠ formal correctness; verification evidence will always carry
  explicit claim scopes.
