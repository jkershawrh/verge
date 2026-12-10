# VERGE Evidence Register

Every claim is bound to on-disk evidence. Claims without evidence links are
false by definition here. Red/amber/green: **green** = measured pass within
the stated scope; **red** = measured failure; **amber** = evidence missing.
Statuses are never averaged into a production claim.

## Current state (updated per milestone)

| # | Claim | Status | Scope | Evidence |
|---|---|---|---|---|
| 1 | Repository scaffold exists with the five-part rubric wired (TDD/BDD/EDD/CDD/CBT suite layout + quality-matrix runner) | GREEN | scaffold files | commit `ceff25c`; `rubric/score.py`; `docs/acceptance.md` |
| 2 | Eight versioned contracts (task, graph, capability, verification-evidence, promotion-record, execution-record, trace, experiment) with golden valid+invalid examples; manifest and disk agree | GREEN | contract files, structural | commit `16b2c18`; `tests/contracts/test_contracts.py` (23 test instances: 7 module + 16 golden-example — count corrected 2026-12-09; the original row undercounted even at that commit) |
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
| 14 | Five-part quality matrix: all suites GREEN | GREEN | this machine, this commit | `rubric/score.py` output: TDD 692, BDD 8, EDD 3, CDD 23, CBT 9 — 0 failed; commit `4ae5184` (counts at that commit — see register freshness, below) |
| 15 | Full vertical slice works end-to-end with REAL wired components (classify → solve → compile → verify → admit → qualify → authorize → execute → reuse) | GREEN | simulated backend; 5 families; frozen datasets | EDD + CBT suites green; commit `4ae5184` |
| 16 | E1-sim: cross-backend graph agreement | GREEN | simulated backends; 50 frozen cases; 5 families | `experiments/e1_sim/results/run-1/result.json` — behavioral equivalence 100%, correctness 100%, structural identity 0% (vs codegen baseline 0%/0%) |
| 17 | E2: self-compiling workflow | GREEN | 40 frozen cases | `experiments/e2_selfcompile/results/run-1/result.json` — 100% correct, 5 LLM calls (one per family), cost/task 4.15 ms (file corrected 2026-12-09: this path was overwritten by the R-17 hardened re-run, which is what now sits there; the original pre-hardening run measured 3.75 ms — git history at `713193e`) |
| 18 | E5: cumulative learning vs baselines | GREEN | 60 frozen + 30 held-out cases | `experiments/e5_cumulative/results/run-1/result.json` — verge 5 LLM calls vs always-llm/no-memory 90; held-out 100% all arms (threshold: ≥ baselines) |
| 19 | E6: total cost per verified task | GREEN | prototype-scale ms, tokens unpriced | `experiments/e6_economics/results/run-1/result.json` — 2.46 ms/verified-task; break-even 51.4 tasks/family on local ms (figures corrected 2026-12-09 to match the file now at this path, which post-dates the R-17-era re-run; the original run measured 1.84 ms / 58.9 — git history at `713193e`; artifact of free simulated LLM; token avoidance 85 calls is the transferable figure) |
| 20 | E8: cross-backend transfer | GREEN | simulated; 50 frozen cases | `experiments/e8_transfer/results/run-1/result.json` — 100% transfer correctness, 0 re-reasoning calls |
| 21 | Independent review (cold reviewer) | GREEN | commit `9154610` audit | reviewer reproduced quality gate + E2/E7 (+E1/E5/E6/E8) exactly; verdict SHIP-WITH-CAVEATS; W-2/W-5 remediated in commits following `cfb299f`; report retained in session evidence |
| 22 | Adversarial validation: 24 probes — 12 BYPASSED, 4 PARTIAL, 8 HELD | GREEN (attack evidence retained; see scope) | attack scripts + outcomes on disk | `experiments/adversarial/REPORT.md` + per-probe results; **6 bypass vectors closed same day** (evidence-graph binding, reactivation freshness, graph-store re-hash, intake canonical-JSON + own-schema guards, ledger-authoritative `authorized()`) — commits `710ca91`, this commit; remaining 6 registered as R-07/R-15/R-16/R-17/R-18/R-19 with Phase 4/5 targets |
| 23 | Sandbox purity + canonicalization soundness under attack | GREEN | 8 canonicalization attacks + op-injection probes | adversarial C-series + S-purity: HELD (no same-digest behavioral divergence; no op/config path escapes the closed registry) |
| 24 | E4: recursive graph evolution — rewrites verified, retained, selected | GREEN | simulated backend; 1 of 5 families has a fusable chain (workload-bounded); speedup is interpreter-internal | `experiments/e4_graph_evolution/results/run-1/result.json` — 2 retained alternatives, fused correctness 1.0, strictly fewer evaluations, selection demo passes; opset v1.1.0 additive (pin-satisfaction equality, documented) |
| 25 | Round-2 quality matrix after all Phase-4 changes | GREEN | this machine/commit | `rubric/score.py`: TDD 757, BDD 8, EDD 3, CDD 23, CBT 10 — 0 failed (counts at that commit — see register freshness, below) |
| 26 | R-17 distribution-gap closure: adversarial case generation flows into property + differential verification; the `string.slice(0,12)` bypass now fails closed | GREEN | closes the KNOWN distribution gap only — not completeness; catalogue itself is learnable (arms race), independence/discrimination fixes remain Phase 5 | 6 red-first tests (5 unit + 1 end-to-end bypass reproduction) — `tests/unit/test_adversarial.py`, `tests/integration/test_adversarial_verification.py`; `src/verge/verification/adversarial.py`; wiring integration |
| 27 | The four compile-verify experiments reproduce under hardened verification (adversarial cases in the pool) | GREEN | same frozen datasets; wall-timing figures vary within noise, deterministic figures identical | E2 (100%, 5 calls), E5 (5 vs 90, held-out 100%), E8 (100%, 0 calls), E4 (2 retained, selection passes) — re-run 2026-10-21 after R-17 integration. **e1-sim and e6 were NOT re-run under the hardened pool** — their run-1 files retain pre-R-17 runs (claim wording corrected 2026-12-09 from "all experiments") |
| 28 | E1-real (frontier tier): claude-haiku-4-5 via racmaas proposes verified capabilities | GREEN | 5 task families, frozen dataset, real model, temperature 0 (hardware-nondeterministic; rates not ids) | `experiments/e1_real/results/run-2-racmaas/result.json` — 5/5 admitted, 50/50 reuse correct, **6 LLM calls / 9,799+1,523 tokens total qualification cost** |
| 29 | E8-real: cross-model transfer from frontier proposer to weak-local reuser | GREEN | claude-qualified capabilities executed by qwen2.5:7b which cannot solve the tasks itself (smoke evidence) | `experiments/e8_real/results/run-2-racmaas/result.json` — 5/5 families qualified, **50/50 correct, 0 transferer LLM calls** (pointer repaired 2026-12-09: the run-label fix `949a7e7` moved this frontier result off `run-1`, which now holds the granite→qwen 30/30 run) |
| 30 | Local 7–8b tier admission rates (tier-curve completion) | GREEN | 5 synthetic families; temperature 0; hardware-nondeterministic rates | `experiments/e1_real/results/run-1/result.json` — granite3.3:8b 3/5, qwen2.5:7b 3/5, COMPLEMENTARY failures (union 4/5), cross-model behavioral agreement 10/10 on jointly-solved families |
| 31 | E10: opset expressiveness measured on a realistic 15-task corpus | GREEN (negative-leaning result, retained per charter) | frontier proposer, frozen corpus, fail-closed throughout | `experiments/e10_opset_expressiveness/results/run-1/result.json` — coverage 2/15 as-is; error analysis: 10 genuine opset gaps (8 predicted + 2 DISCOVERED: paired/case-preserving processing, composed conditionals) + 3 proposer format-failures on expressible tasks (all caught at compile/verification, zero wrong admissions) |
| 32 | E10 with engine-level bounded repair: format-failures convert, semantic failures persist | GREEN (measured) | same frozen corpus; repair round active | run-2-with-repair: coverage 4/15 (from 2/15) — t03/t04 converted; t01 format-fixed but semantically wrong after repair (proposer-limited, not opset gap); 10 genuine gaps unchanged; `evidence/E10_ANALYSIS.md` |
| 33 | E9: multi-proposer pooling — union coverage, emergent fallback, frontier minimization | GREEN | frozen dataset; 3 real proposers; temperature 0 | `experiments/e9_proposer_pooling/results/run-1/result.json` — **5/5 coverage, 50/50 reuse at zero LLM; frontier model invoked exactly ONCE (1,841 tokens) for the single family no local model could compose; each subsequent proposer spent zero LLM on closed families** |
| 34 | E9 phase B: pairwise behavioral equivalence of independently admitted capabilities across all three proposer pairs | GREEN | frozen dataset; all comparable family-pairs | same manifest — **80/80 agreement** (granite↔qwen, granite↔claude, qwen↔claude; 8 comparable family-pairs, zero disagreements): one canonical verified capability per family regardless of which model derives it |
| 35 | R-07 closed: promotion ledger anchored on the REAL are-immutable-ledger | GREEN | local podman deployment (Postgres 16, role-verified no-UPDATE/DELETE, V3 canonical hashes); anchored mode via registry injection | `tests/integration/test_are_ledger.py` — 2 tests green on consecutive runs (idempotency + persistent-state replay verified live); commit `3c250bf`+ |
| 36 | E11: family-repetition structure measured on a REAL production stream | GREEN | infra01 state backups @fb88504 (external, digested); observability signals — measures the necessary condition, not end-to-end VERGE value in that domain | `experiments/e11_repetition/results/run-1/result.json` — **17,621,793 signals / 171 type families (103,051× repetition); hypothetical accumulation avoidance 99.999% at type granularity, 99.96% at type:context** |
| 37 | E12: consensus oracle — cross-proposer agreement as oracle-free admission evidence | GREEN | 20 tasks, 3 real proposers, hidden two-tier truth; n=20 is a SMALL sample — precision 1.0 is a point estimate, not a bound | `experiments/e12_consensus/results/run-1/result.json` — **consensus precision 1.0 (5/5 admitted tasks all-correct), ZERO false agreements (no pair agreed on a wrong answer), coverage 5/20 (conservative: admits only independent agreement); solo baselines claude 7/20, granite 4/20, qwen 4/20** |
| 38 | E13: coding-task difficulty frontier (opset v1.1 baseline) | GREEN | 20 tasks (5 levels × 4), 3 real proposers, hidden references on adversarial+seeded probes, one repair round | `experiments/e13_coding_ladder/results/run-1-baseline-v1.1/result.json` — **D1 only clearable level (admission 25%, claude only); D2–D5 at 0% admission despite 75–92% compile rates — the barrier is opset expressiveness, not proposer format-ability. D4 additionally degrades format validity to 42%. Median graph size: D1=5 nodes, D2=4, D3=2, D4=1, D5=6** (evidence repointed 2026-12-09: `run-1` at the old path was overwritten by the enmaas 4th-proposer control run `3f9cba6`; the baseline artifact was restored byte-identical from commit `39512b0` — commit `d5716b6`. The v1.2 re-run measuring the envelope shift remains in flight) |

| 39 | Onboarding validation gate passes against the infra01 pilot deployment (26 tools, incl. `revoke_capability`) | GREEN | pilot namespace, single replica; empirically learnable corpus (83 cases generated from the same rules table) — empirical tier, not proof; the backend credential is a personal dev key that will expire | `validation-report.json` (governed-ai-platform `main` @ `4a5f67d`) — infra01 route, 2026-11-20T21:03:13Z, **83/83** (boundary 12/12, adversarial 9/9, escalate 6/6, midrange 56/56), **0 corpus LLM calls** (83/83 cache hits), qualification 2 LLM calls; criteria digest `11393450…` and corpus digest `4fc8bd45…` both match the files on `main`; image `verge-gateway:5ad229d` = digest `sha256:214929e7…`, same digest as the running pod. In-process baseline: `validation-report-local-green.json` (83/83, 1.9 ms vs 88.1 ms median cache-hit — transport only) |

| 40 | External security audit (2026-12-09): the unauthenticated `/api/v1/*` REST mirror and unbounded request bodies — both Critical, both previously unregistered — closed; every gateway route fail-closed authenticated; mutating paths single-writer serialized; `consume_events`/`provision_domain` traversal gadgets closed; generic error responses with server-side detail | GREEN | gateway surface only; hermetic tests; the deployed pilot image (`5ad229d`) predates these fixes and must be rebuilt before the route is trusted | commit `f8871d9`; 44 red-first tests — rewritten `tests/unit/test_rest_api.py` + new `test_gateway_body_cap.py`, `test_traversal_hardening.py`, `test_gateway_mutation_lock.py`, `test_health_probe_cache.py`, `test_error_hygiene.py` |

| 41 | R-18 closed: per-value operand caps (max_int_bits 20k, max_string_bytes 1 MiB, max_list_len 100k) enforced at the `_evaluate` choke point at every nesting depth, plus a cumulative 64 MiB allocation budget over memoized results; NaN-timeout fail-open hole fixed | GREEN | in-process interpreter; regression pins reproduce the measured attacks structurally; residual: no intra-op interruption — the worst legal application is slow-but-bounded (interpreter docstrings) | commit `49ef1a9`; 30 red-first tests + 1 engine-seam CBT test — `tests/unit/test_runtime_resource_caps.py`, `tests/integration/test_adversarial_verification.py` |

| 42 | R-20 partially closed: oracle-less novel-type capabilities are HELD at `qualified` (fail-closed default; submitter-declared acceptance is never automatic authority — the result says so, naming the gate); the F11 advisively-revoked resurrect by resubmission is closed; the second step is a new admin-gated `authorize_capability` tool with every store legal-transition/evidence/blacklist invariant, idempotency, and the AUTHENTICATED principal recorded in the promotion ledger (`human-approval`) | GREEN | engine + gateway + registry authority paths; known-family (oracle-present) flows byte-identical to before; residuals registered honestly in R-20: the admin is the trust anchor for submitter-declared acceptance — no consensus/adjudication tier at the authorize step; the env opt-in is deployment-global and a declared trust decision | commit `c5386ca`; red-first: 7 hold tests (`test_engine_authorization_hold.py`, incl. a live F11-resurrect reproduction and the constant-graph attack over real wiring) + 10 tool tests (`test_capability_authorization_mcp.py`; 26→27 count pin updated red-first); F11 resurrect events observed `['qualify','authorize','revoke','reactivate','qualify','authorize']` pre-fix |

| 43 | R-15 tampering closed at decision time: `_require_authorizing_evidence` re-verifies every referenced record's content digest (verdict-flipped evidence files are typed refusals, promotion refused, nothing appended), and `get()` re-verifies each manifest's declared `capability_id` binding (the `get_graph` discipline extended to projections; tampered id → None → fails closed everywhere) | GREEN | stored-artifact TAMPERING only — FABRICATION of fresh digest-consistent records remains open (R-15 keeps its open status; signatures/provenance are future work); mutable projection fields remain ledger-caught per D-010 | commit `c5386ca`; red-first: 3 tests in `tests/unit/test_registry.py` (tamper-then-authorize succeeded pre-fix) |

| 44 | Honest meters and mechanics: refusal paths report `1 + repairs` llm_calls (was hardcoded 1 — cost-per-verified-task accounting understated refused work); explanation routing names the actual task type with families under `authorized_families` via a new public engine property (was a mislabeled engine-private SET reaching across the boundary); same-millisecond gateway task ids no longer collide (uuid segment; id surfaced in the response); `score_value` labels $0.01/3s as fixed placeholders, not "(conservative)"; all REST GET handlers dispatch through the threadpool; SaaS state bounded (per-tenant usage deque cap 10k; rate-limiter key eviction, never-refuse-under-saturation); `DomainKitProvisioner` validates names internally (traversal refused with nothing created) | GREEN | unit scope; bounded-state caps change HEADLINE freshness honestly: usage statistics are computed over the newest N retained events (docstring) | commits `9463357` (state bounding + provisioner — carried onto main by the guardian-contract merge) and `c5386ca` (meters + mechanics); red-first: 2 engine accounting tests, 3 gateway mechanics tests, 1 REST-GET loop test (its first measurement corrected — the blocked loop swallows the sleep behind which the old style hid), 5 domain-kit + 10 saas tests |

| 45 | Doc-and-build drift round (audit residuals): every schema on disk is golden-covered (event-envelope pair added; the completeness test now derives from the directory so a future 10th schema cannot silently skip CDD — the pair is rejected/accepted for all the right reasons); the production image stops lying (curl healthcheck that could never pass on python:3.12-slim replaced with stdlib; uv builder pinned 0.13.8 not :latest; `VERGE_ROOT=/data/registry` default kills the F15 self-DoS trap; tests+rubric dropped from the image); unused `hypothesis` dependency removed (lock 52→49, nothing ever imported it); the repo manifest now deploys the gateway it claims to (8791, real env var, probe timeouts, R-21 single-replica rationale, pointer to the authoritative pilot path); ARCHITECTURE module-map addendum lists the actual product shell incl. two honestly-UNWIRED modules; D-008 amended (the fastapi/uvicorn runtime deps and the uv 0.13.8 reality it omitted); R-16/R-19 cross-references repaired to REPORT.md's real probe letters (I, P4-2); the two experiment-directory spellings documented as convention; PRODUCT_ROADMAP gains the product↔research phase map and the component-maturity caveat | GREEN | goldens: CDD suite; build/build-deps: image not rebuilt here (next pilot build validates end-to-end); docs: read-level corrections cross-checked against INTEGRATION_MATRIX/REPORT.md | commit `3b94d11`; docs commit (this round); CDD red-first: 2 new golden cases + the hardened completeness test observed red on the missing pair |

### Re-verification (row 39, 2026-11-22)

Re-checked rather than assumed, two days after the gate run and against the
same container that produced it (pod started `2026-11-20T21:01:48Z`, gate at
`21:03:13Z`, 0 restarts since):

- deployment image `verge-gateway:5ad229d`, registry tags `:latest` and
  `:5ad229d`, and the pod's `imageID` all resolve to `sha256:214929e7…`;
- `/mcp tools/list` returns **26 tools**, including `revoke_capability`;
- the backend credential is still valid — `GET /v1/models` → `200`
  (67-byte key, digest `60b54f5c…`), and `rits/zai-org/glm-5-3` is offered,
  matching `ENMAAS_MODEL` in `src/verge/backends/openai_compat.py`.

This is an artifact-identity check, not a new gate run: the image and the pod
are unchanged, so a re-run would re-measure the same bytes. It should be
repeated whenever the credential is rotated or the image moves.

### Negative evidence retained (row 39)

- **A stale backend credential fails closed.** The first infra01 attempt
  returned `status=error` × 83 on `HTTP 401`, qualification `status=error`,
  `llm_calls=0`, `created_capability=false`. Nothing was admitted and no
  capability was created — the gate refused in 0.9 s rather than passing a
  broken backend. `--revise` separately revoked the stale matching capability
  (`498704a4…`) that would otherwise have been reused.
- **`/health` is not a credential check.** The deployment reported
  `"verge":"ok"` while every model call 401'd; reachability and authorization
  are different facts. Pre-flight is a digest comparison of the key inside the
  pod (`DEPLOYMENT.md`).
- **Corpus coherence is a declaration property, not a capability property.**
  An earlier corpus sampled `failed_checks` independently of `ci_all_green`,
  producing 28 self-contradictory cases that no label could satisfy. Deriving
  the rendered field removed the impossibility; the capability was never at
  fault for those.

## Standing honesty notes

- H0-mvp is supported **within its declared scope only**: simulated
  backends, synthetic data-transform families, single machine. It is NOT
  established for real models or broader domains (Phase 5).
- Simulated backends demonstrate mechanism, not model-independence (see
  RESEARCH_HYPOTHESES.md constraints).
- Test-passing ≠ formal correctness; verification evidence always carries
  explicit claim scopes.
- **Register freshness.** Matrix counts in a row are a snapshot at the commit
  that row names — never the present state of the suite. As of 2026-11-21
  (re-run, unchanged from the 2026-11-20 snapshot) the matrix is TDD 1019,
  BDD 8, EDD 3, CDD 23, CBT 11 (0 failed); and as of 2026-12-09, after the
  gateway hardening (`f8871d9`) and runtime caps (`49ef1a9`) commits, the
  matrix is **TDD 1098, BDD 8, EDD 3, CDD 23, CBT 14 — 1,146 executed, 0
  failed** (CBT 14 with the local ARE ledger service up; 12 without it);
  and as of 2026-12-10, after the P2 authorization round (`c5386ca`,
  plus `9463357` via the guardian-contract merge), the matrix is
  **TDD 1147, BDD 8, EDD 3, CDD 23, CBT 14 — 1,195 executed, 0 failed**
  (CBT 14 with the local ARE ledger service up); and after the same-day
  doc-drift round (`3b94d11`, which adds the event-envelope golden
  pair and hardens the completeness test) **CDD is 25** — total
  **1,195 measured without the ARE service / 1,197 with it**.
  Earlier rows are lower because they describe earlier trees, not because
  coverage shrank. A current count belongs here, not by rewriting a
  historical row.
