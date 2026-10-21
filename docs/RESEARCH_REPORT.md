# VERGE: Verified Execution & Recursive Graph Evolution

**A model-agnostic computational substrate for accumulating verified
executable capabilities — system, evidence, and boundaries.**

Research report, Round 1–3 (Phases 0–5a). Every claim in this report links
to an on-disk artifact; see `EVIDENCE_REGISTER.md` for the full claim chain
and `REPRODUCING.md` for exact reproduction commands.

---

## Abstract

We test the hypothesis that a model-independent computational substrate
can accumulate verified executable capabilities through program synthesis,
graph composition, and governed optimization — reducing the inference and
computational cost of future tasks without retraining foundation models or
sacrificing correctness. We built VERGE: a platform that compiles LLM
solution proposals into typed dataflow graphs over a closed pure-op
operating set, admits them only through static, property-based,
differential, and adversarially-seeded verification, and serves them
thereafter from a content-addressed registry at zero LLM cost. In
experiments on frozen datasets with real models, a frontier-class proposer
(claude-haiku-4-5) qualified five task families for a one-time cost of 6
LLM calls / 11,322 tokens; subsequent execution — including by a weaker
model that cannot compose the tasks itself — was 100% correct at zero
marginal LLM cost. Local 7–8B proposers admitted 3/5 families each with
complementary failures (union 4/5), and their independently-derived
programs were behaviorally equivalent (10/10) on jointly-solved families.
Adversarial validation (24 probes) bypassed 12 governance vectors; 7 were
closed with regression tests, and 5 remain registered with phased fixes.
We conclude the mechanism is validated within its scope (pure
data-transformation families, synthetic frozen datasets, prototype
infrastructure), and we identify opset expressiveness — not the
accumulation mechanism — as the binding constraint on generality.

## 1. The hypothesis

> A model-independent computational substrate can accumulate verified
> executable capabilities through multi-agent interaction, program
> synthesis, graph composition, and governed optimization — reducing the
> inference, latency, and computational cost of future tasks without
> retraining foundation models or sacrificing correctness.

Treated as falsifiable throughout: every experiment had pre-frozen
datasets, pre-declared thresholds, and retained negative evidence
(`RESEARCH_HYPOTHESES.md`).

## 2. System definition

VERGE (Python, ~10 modules, 807+ tests across five suites) implements one
loop:

1. **Task intake (L1)** — typed, versioned contracts with acceptance
   criteria; non-canonical inputs and self-inconsistent schemas rejected
   at the door.
2. **Routing (L2)** — Cascade-derived classifier (domain-consumer adapter
   over the real `cascade-compression@3efddb5` pipeline): known family →
   registry; novel → generative lane.
3. **Proposal (L4)** — any OpenAI-compatible or Ollama endpoint emits a
   structured solution trace (bounded retries with format feedback; real
   token accounting; no self-oracle).
4. **Compilation (L5)** — traces compile to typed dataflow graphs over a
   closed 52-op pure opset (v1.1.0); greedy canonicalization makes
   structural identity naming- and order-independent; graphs are
   content-addressed by canonical digest.
5. **Verification (L6)** — static validation, property testing (declared
   expectations + schema-conformant generation), differential testing
   against task-level ground truth, and an adversarial case catalogue
   (boundary lengths, unicode, empties, extremes). Empirical confidence is
   never conflated with proof; every evidence record carries a mandatory
   claim scope.
6. **Governance (L7)** — candidate → qualified → authorized, with
   evidence-bound authorization (evidence must exist, pass, and be bound
   to the capability's graph), advisory/permanent revocation with content
   blacklisting, fresh-evidence reactivation, and a hash-chained promotion
   ledger as the authority source of truth (projections are rebuildable;
   executability is ledger-authoritative).
7. **Execution (L8)** — sandboxed interpreter: closed op registry, no
   eval/exec/import/io (source-scan enforced), node-evaluation budgets,
   timeouts, output-size guards.
8. **Memory (L3/L9)** — content-addressed capability/graph/evidence store
   with exact-signature lookup; cross-model reuse requires no access to
   the originating reasoning.

The design separates **discovery, verification, authorization, and
execution**; a verified capability never automatically gains authority.

## 3. Method

- **Rubric**: TDD/EDD/CDD/BDD/CBT with red/amber/green evidence statuses;
  a passing unit test never turns a capability green; statuses are never
  averaged into production claims (`docs/acceptance.md`).
- **EDD**: all datasets and thresholds frozen before measurement
  (digests in experiment manifests).
- **Independent verification**: every component built by a subagent was
  re-run and source-audited by the integrator; a cold reviewer reproduced
  the quality gate and all experiments (verdict: SHIP-WITH-CAVEATS,
  caveats remediated); an adversarial agent attacked the live system
  (24 probes, artifacts retained).

## 4. Results

### 4.1 The tier curve (real models, frozen 50-case dataset)

| Proposer | Admission | One-time qualification cost | Reuse correctness |
|---|---|---|---|
| claude-haiku-4-5 (racmaas) | **5/5** | 6 calls, 11,322 tokens | 50/50, 0 LLM |
| granite3.3:8b (local) | 3/5 | 5 calls, 9,050 tokens | 30/30, 0 LLM |
| qwen2.5:7b (local) | 3/5 | 4 calls, 6,001 tokens | 30/30, 0 LLM |

- Local failures were **complementary** (granite: sort/normalize; qwen:
  reverse/normalize) — a two-proposer local pool covers 4/5 families.
- Cross-model behavioral agreement on jointly-solved families: **10/10**
  (independent architectures produced equivalent verified programs).
- **Multi-proposer pooling (E9)**: a cheap-first pool (granite → qwen →
  claude) reached **5/5 coverage with the frontier model invoked exactly
  once** (1,841 tokens) — for the single family no local model could
  compose — and 50/50 reuse at zero LLM. Pairwise equivalence across all
  three proposer pairs: **80/80** on every comparable family-pair — one
  canonical verified capability per family, regardless of which model
  derives it.
- All wrong proposals (both local models on their failed families) were
  discarded by verification at token cost only — no incorrect capability
  was ever admitted.

### 4.2 Cross-model transfer (the thesis in one result)

Capabilities qualified by claude-haiku were executed by qwen2.5:7b — a
model that cannot compose these tasks itself — **50/50 correct with zero
transferer LLM calls** (and granite→qwen 30/30 at zero). No traces, no
reasoning transfer: only the content-addressed graph crossed the model
boundary.

### 4.3 Accumulation and economics (simulated, frozen datasets)

- Self-compilation (E2): 40 tasks, 100% correct, 5 LLM calls (one per
  family).
- Cumulative learning (E5): VERGE 5 LLM calls vs 90 for always-LLM and
  no-memory baselines at equal 100% held-out correctness.
- Economics (E6): 1.84 ms per verified task (full phase decomposition);
  local-ms break-even is an artifact of free simulated LLM — the
  transferable figure is token avoidance (85 calls on the E5 run).
- Graph evolution (E4): map-chain-fusion rewrites verified and retained;
  strictly fewer node evaluations on every input; benchmark-guided
  selection serves the fused capability.

### 4.4 Governance and adversarial evaluation

- Enforcement (E7): revoked/expired/tampered/schema-drifted/unevidenced
  capabilities all refused (6/6 scenarios).
- Adversarial validation: 24 probes — sandbox purity and canonicalization
  soundness HELD; 12 governance vectors BYPASSED, of which 7 were closed
  same-round with red-first regression tests (evidence-graph binding,
  reactivation freshness, store re-hash, intake guards,
  ledger-authoritative executability, revocation classes, adversarial
  verification cases). 5 remain open with phased fixes (R-07 unanchored
  ledger highest; R-15 forged evidence; R-16 principals; R-18 runtime
  resources; R-19 alias duplicates).

## 5. Interpretation

The mechanism chain — **real proposal → verification → admission →
zero-LLM cross-model reuse** — held at every model tier tested. The
economically interesting shape emerged exactly as the hypothesis
predicted: correctness is enforced by verification rather than trusted
from the proposer, so cheap, unreliable, and complementary proposers
become safe contributors, and one strong proposer's work becomes every
model's capability. The frontier model was needed only for the single
2-op composition family that both local models failed.

## 6. Limitations and threats to validity

1. **Opset expressiveness bounds generality — now MEASURED (E10)**: on a
   frozen 15-task corpus of realistic transformation classes, opset v1.1.0
   admitted 2/15 as-is (~5/15 predicted with engine-level repair feedback);
   10 genuine gaps in two classes (missing op families; element-op
   composition limits). The ranked v1.2 agenda is in
   `evidence/E10_ANALYSIS.md`. No claim about production workloads.
2. **Five synthetic families, one frozen dataset each**: no claim about
   production workloads.
3. **Verification is empirical, never proof**: finite-sample agreement
   with declared oracles; the adversarial catalogue closes known
   distribution gaps but is itself learnable (R-15/R-17).
4. **Proposer-as-oracle remains structurally open** for real attackers
   (simulated backends' oracles are task specs; independent-oracle
   requirements are Phase 5b).
5. **Prototype infrastructure — ledger anchor CLOSED**: the promotion chain
   now runs on the real are-immutable-ledger in anchored mode (Postgres 16,
   role-verified no-UPDATE/DELETE, V3 canonical hashes; live-tested
   including persistent-state replay), closing the adversarial tail-forgery
   finding R-07. Remaining prototype limits: single-node deployment, O(n)
   authority replays, single-process registry.
6. **Hardware nondeterminism** at temperature 0: rates, not capability
   ids, are comparable across runs.
7. **One frontier proposer tier** (haiku-4-5); sonnet-class and
   API-budgeted tiers untested.
8. **The economics assumption is now measured on real data**: a real
   production stream (infra01, 17.6M signals across 171 type families —
   103,051× repetition) satisfies the family-structure necessary condition
   by five orders of magnitude (`experiments/e11_repetition`). That stream
   is observability classification, not data transformation — the oracle
   question (Rub 2) and opset breadth (Rub 1) remain the binding
   constraints for transferring this economics to general task workloads.

## 7. Related work (ecosystem)

VERGE is built on, and differs from, an existing governed-inference
ecosystem: Cascade Compression (selective reasoning and inference
avoidance — VERGE is a domain consumer, not a modifier of its
semantics); earned-authority-kit and agent-promotion (qualification
lifecycles — VERGE implements the capability-scoped variant against
Apache-2.0-aligned contracts); are-immutable-ledger (the production
evidence substrate — VERGE's JSONL chain is its hermetic stand-in);
gcl-oss (proposal-only governance kernel). The novel combination is the
**content-addressed, verification-gated, cross-model capability registry**
— to our knowledge, the demonstration that a capability qualified by one
model can be executed correctly and LLM-free by a different model that
cannot derive it is not present in any surveyed repository.

## 8. Reproduction

See `REPRODUCING.md`. Everything runs on a single laptop:
`uv sync && uv run python rubric/score.py` (quality gate), then any
experiment runner. Real-model experiments require a local Ollama server
or the racmaas gateway (bounded, owner-authorized use — D-015).

## 9. Status and next steps

Phases 0–5a complete; Phase 5b (multi-proposer pooling, E9) in flight at
time of writing. Roadmap: ARE ledger anchoring (closes R-07), opset
expressiveness measurement (E10) before any opset expansion, independent
oracles, and the llm-d-sc semantic lane. The full decision trail is in
`DECISION_LOG.md` (D-001 through D-015).
