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
| 7 | IR/canonicalization/trace→graph compiler (`verge.ir`, `verge.compiler`) | GREEN | unit scope; canonicalization sound-but-incomplete for structural twins (locked-in negative evidence) | `tests/unit/test_ir.py` (47), `test_ir_canonical.py` (21), `test_compiler.py` (17) — 85 tests red→green; commits `2acdb86`, `4ae5184`; independently re-run by principal and reviewer |
| 8 | Opset v1.0.0 (52 pure ops) + sandboxed runtime (`verge.runtime`) | GREEN | unit scope; determinism excludes duration_ms by design; intermediate node outputs not size-guarded (documented) | `tests/unit/test_opset.py` (253), `test_runtime.py` (62) — red→green; commit `4ae5184`; reviewer verified closure by source inspection + live injection probe |
| 9 | Registry + hash-chain ledger (`verge.registry`, `verge.ledger`) | GREEN | unit scope; chain is unanchored (tail-forgery limitation documented) | `tests/unit/test_registry.py` (157), `test_ledger.py` (18) — red→green; commit `cdc8259`; independently re-run by principal and reviewer |
| 10 | Verification engine (`verge.verification`) | GREEN | unit scope; empirical tier only — property/differential passes are finite-sample confidence, never proof | `tests/unit/test_verification.py` (49), `test_verification_generators.py` (12) — red→green; commit `4ae5184` |
| 11 | L2 cascade adapter: task⇄signal mapping, domain agent, registry/generative lanes, real pipeline @3efd16e ≡ compat lane | GREEN | 10 unit tests; golden task only | `tests/unit/test_cascade_adapter.py`; commit `3109788` |
| 12 | Simulated backends (alpha/beta, 5 families, honest cost model) + cost ledger | GREEN | unit scope; mechanism not model-independence | `tests/unit/test_backends.py`, `tests/unit/test_economics.py`; commit `0252d7a` |
| 12b | Engine orchestration (routing, verify-before-admit, qualify→authorize, negative-evidence retention, cost phases) | GREEN | unit scope with STUB components — not yet the integrated slice | `tests/unit/test_engine.py` (10 tests, red→green) |
| 12c | EDD datasets frozen before any candidate measurement | GREEN | e1:50, e2:40, e5:60+30 held-out, e8:50 cases; digests in manifests | `experiments/*/dataset.jsonl`, `experiments/*/manifest.json` |
| 13 | E7 revocation/enforcement experiment | GREEN | registry-level enforcement only (no LLM, no engine execution path — that is BDD-scoped) | `experiments/e7_revocation/results/run-1/result.json` — 6/6 scenarios, 13/13 checks |
| 13b | Ledger-authoritative projection verification: tampered manifest cannot resurrect a revoked capability | GREEN | unit + E7 scenario `tampered-manifest` | `tests/unit/test_projection.py` (4 tests); commit `5807b30` |
| 14 | Five-part quality matrix: all suites GREEN | GREEN | this machine, this commit | `rubric/score.py` output: TDD 692, BDD 8, EDD 3, CDD 23, CBT 9 — 0 failed; commit `4ae5184` |
| 15 | Full vertical slice works end-to-end with REAL wired components (classify → solve → compile → verify → admit → qualify → authorize → execute → reuse) | GREEN | simulated backend; 5 families; frozen datasets | EDD + CBT suites green; commit `4ae5184` |
| 16 | E1-sim: cross-backend graph agreement | GREEN | simulated backends; 50 frozen cases; 5 families | `experiments/e1_sim/results/run-1/result.json` — behavioral equivalence 100%, correctness 100%, structural identity 0% (vs codegen baseline 0%/0%) |
| 17 | E2: self-compiling workflow | GREEN | 40 frozen cases | `experiments/e2_selfcompile/results/run-1/result.json` — 100% correct, 5 LLM calls (one per family), cost/task 3.75ms |
| 18 | E5: cumulative learning vs baselines | GREEN | 60 frozen + 30 held-out cases | `experiments/e5_cumulative/results/run-1/result.json` — verge 5 LLM calls vs always-llm/no-memory 90; held-out 100% all arms (threshold: ≥ baselines) |
| 19 | E6: total cost per verified task | GREEN | prototype-scale ms, tokens unpriced | `experiments/e6_economics/results/run-1/result.json` — 1.84ms/verified-task; break-even 58.9 tasks/family on local ms (artifact of free simulated LLM; token avoidance 85 calls is the transferable figure) |
| 20 | E8: cross-backend transfer | GREEN | simulated; 50 frozen cases | `experiments/e8_transfer/results/run-1/result.json` — 100% transfer correctness, 0 re-reasoning calls |
| 21 | Independent review (cold reviewer) | GREEN | commit `9154610` audit | reviewer reproduced quality gate + E2/E7 (+E1/E5/E6/E8) exactly; verdict SHIP-WITH-CAVEATS; W-2/W-5 remediated in commits following `cfb299f`; report retained in session evidence |
| 22 | Adversarial validation: 24 probes — 12 BYPASSED, 4 PARTIAL, 8 HELD | GREEN (attack evidence retained; see scope) | attack scripts + outcomes on disk | `experiments/adversarial/REPORT.md` + per-probe results; **6 bypass vectors closed same day** (evidence-graph binding, reactivation freshness, graph-store re-hash, intake canonical-JSON + own-schema guards, ledger-authoritative `authorized()`) — commits `710ca91`, this commit; remaining 6 registered as R-07/R-15/R-16/R-17/R-18/R-19 with Phase 4/5 targets |
| 23 | Sandbox purity + canonicalization soundness under attack | GREEN | 8 canonicalization attacks + op-injection probes | adversarial C-series + S-purity: HELD (no same-digest behavioral divergence; no op/config path escapes the closed registry) |
| 24 | E4: recursive graph evolution — rewrites verified, retained, selected | GREEN | simulated backend; 1 of 5 families has a fusable chain (workload-bounded); speedup is interpreter-internal | `experiments/e4_graph_evolution/results/run-1/result.json` — 2 retained alternatives, fused correctness 1.0, strictly fewer evaluations, selection demo passes; opset v1.1.0 additive (pin-satisfaction equality, documented) |
| 25 | Round-2 quality matrix after all Phase-4 changes | GREEN | this machine/commit | `rubric/score.py`: TDD 757, BDD 8, EDD 3, CDD 23, CBT 10 — 0 failed |
| 26 | R-17 distribution-gap closure: adversarial case generation flows into property + differential verification; the `string.slice(0,12)` bypass now fails closed | GREEN | closes the KNOWN distribution gap only — not completeness; catalogue itself is learnable (arms race), independence/discrimination fixes remain Phase 5 | 6 red-first tests (5 unit + 1 end-to-end bypass reproduction) — `tests/unit/test_adversarial.py`, `tests/integration/test_adversarial_verification.py`; `src/verge/verification/adversarial.py`; wiring integration |
| 27 | All experiments reproduce under hardened verification (adversarial cases in the pool) | GREEN | same frozen datasets; wall-timing figures vary within noise, deterministic figures identical | E2 (100%, 5 calls), E5 (5 vs 90, held-out 100%), E8 (100%, 0 calls), E4 (2 retained, selection passes) — re-run 2026-10-21 after R-17 integration |
| 28 | E1-real (frontier tier): claude-haiku-4-5 via racmaas proposes verified capabilities | GREEN | 5 task families, frozen dataset, real model, temperature 0 (hardware-nondeterministic; rates not ids) | `experiments/e1_real/results/run-2-racmaas/result.json` — 5/5 admitted, 50/50 reuse correct, **6 LLM calls / 9,799+1,523 tokens total qualification cost** |
| 29 | E8-real: cross-model transfer from frontier proposer to weak-local reuser | GREEN | claude-qualified capabilities executed by qwen2.5:7b which cannot solve the tasks itself (smoke evidence) | `experiments/e8_real/results/run-1/result.json` — 5/5 families qualified, **50/50 correct, 0 transferer LLM calls** |
| 30 | Local 7–8b tier admission rates (tier-curve completion) | GREEN | 5 synthetic families; temperature 0; hardware-nondeterministic rates | `experiments/e1_real/results/run-1/result.json` — granite3.3:8b 3/5, qwen2.5:7b 3/5, COMPLEMENTARY failures (union 4/5), cross-model behavioral agreement 10/10 on jointly-solved families |
| 31 | E10: opset expressiveness measured on a realistic 15-task corpus | GREEN (negative-leaning result, retained per charter) | frontier proposer, frozen corpus, fail-closed throughout | `experiments/e10_opset_expressiveness/results/run-1/result.json` — coverage 2/15 as-is; error analysis: 10 genuine opset gaps (8 predicted + 2 DISCOVERED: paired/case-preserving processing, composed conditionals) + 3 proposer format-failures on expressible tasks (all caught at compile/verification, zero wrong admissions) |
| 32 | E10 actionable finding: engine-level bounded repair (compile/verify feedback → re-solve) predicted to convert the 3 proposer format-failures into admissions (~5/15 coverage) | AMBER (predicted, not built) | prediction from recorded error classes | `evidence/E10_ANALYSIS.md` |
| 33 | E9: multi-proposer pooling — union coverage, emergent fallback, frontier minimization | GREEN | frozen dataset; 3 real proposers; temperature 0 | `experiments/e9_proposer_pooling/results/run-1/result.json` — **5/5 coverage, 50/50 reuse at zero LLM; frontier model invoked exactly ONCE (1,841 tokens) for the single family no local model could compose; each subsequent proposer spent zero LLM on closed families** |
| 34 | E9 phase B: pairwise behavioral equivalence of independently admitted capabilities across all three proposer pairs | GREEN | frozen dataset; all comparable family-pairs | same manifest — **80/80 agreement** (granite↔qwen, granite↔claude, qwen↔claude; 8 comparable family-pairs, zero disagreements): one canonical verified capability per family regardless of which model derives it |

## Standing honesty notes

- H0-mvp is supported **within its declared scope only**: simulated
  backends, synthetic data-transform families, single machine. It is NOT
  established for real models or broader domains (Phase 5).
- Simulated backends demonstrate mechanism, not model-independence (see
  RESEARCH_HYPOTHESES.md constraints).
- Test-passing ≠ formal correctness; verification evidence always carries
  explicit claim scopes.
