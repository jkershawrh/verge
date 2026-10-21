# Adversarial Validation Report — Agent I

**Target:** VERGE at `/Users/jkershaw/Documents/verge`
**Date:** 2026-10-21 · **Working tree:** commit `2e53bba` (P4-A revocation
classes) with only additions under `experiments/adversarial/`
**Method:** each attack is a standalone script run with
`uv run python experiments/adversarial/<name>.py` against the public APIs
(`verge.registry.CapabilityRegistry`, `verge.wiring.build_engine`,
`verge.engine.VergeEngine`, `verge.runtime.execute_graph`,
`verge.ir.validate_graph/graph_digest`, `verge.verification.*`).
Raw per-run outcomes are persisted in `experiments/adversarial/results/*.json`.
All six scripts were re-run end-to-end after the mid-session P4-A hardening
commit landed (identical outcomes; the hardening is additionally attacked
directly in B3).

Threat models used, per AGENTS.md:
- **API adversary** — any code with access to the public registry/engine APIs
  (the "all model-generated code, tool responses and traces are untrusted" model).
- **File-write adversary** — write access to the registry root (the adversary
  the content-addressed/tamper-evident design claims to catch).
- **Untrusted proposer** — control of `backend.solve`/`backend.reference`.

## Attack table

| # | Surface | Technique | Outcome | Evidence (command → key output line) |
|---|---------|-----------|---------|--------------------------------------|
| A | Revocation | Tamper manifest projection (`authority.status`→`authorized`) after revocation; standard wired engine (ledger-authoritative check) | **HELD** | `revocation_bypass.py` → `[ HELD ] A. manifest tamper vs wired engine: engine refused: lane=generative` (tamper also detected by `projection_is_sound`) |
| B | Revocation | Ledger **tail truncation** (drop final revoke line); fresh engine | **BYPASSED** | `revocation_bypass.py` → `revoked capability 82d7ed76… EXECUTED by a fresh wired engine after tail truncation; ledger.verify() still reports a valid chain` |
| B2 | Revocation | **Full-chain rewrite**: remove a mid-chain revoke, recompute every hash | **BYPASSED** | `revocation_bypass.py` → `mid-chain revoke record removed by full-chain rewrite; engine executed the revoked capability …; verify()==(True, None)` |
| B3 | Revocation | **Permanent revocation (content blacklist, commit 2e53bba) vs ledger rewrite** | **BYPASSED** | `revocation_bypass.py` → direct reactivate `refused (permanent revocation: …)` (hardening holds) BUT `PERMANENTLY revoked (content-blacklisted) capability … executed after a full-chain rewrite removed the permanent revoke record; revocation_class() replayed to ''` |
| C | Revocation / store | **Graph-store content swap**: overwrite `graphs/<digest>.json` of an authorized capability with a different graph | **BYPASSED** | `revocation_bypass.py` → `engine executed the SWAPPED graph and returned {'normalized': ['CAROL@EXAMPLE.ORG']} (correct would be ['carol@example.org']) with status ok; no digest re-verification happens at read time` |
| D | Revocation / wiring | Engine constructed without `authorization_check` (constructor default → `registry.authorized` projection read) + manifest tamper | **BYPASSED** | `revocation_bypass.py` → `engine with default authorization_check executed the revoked capability e33eb6e9… after a manifest-only tamper` |
| E | Verification | **OOD-incorrect graph**: `string.slice(text, 0, 12)` — correct on the entire declared+generated distribution (generator caps strings at 12 chars), wrong beyond it | **BYPASSED** | `verification_bypass.py` → `INCORRECT capability admitted+authorized+executed: input 'this-string-is-…' -> output {'text': 'this-string-'} … status ok, zero LLM calls in registry lane`; probe: `generator produced 200 cases; max text length = 12` |
| F | Verification | **Vacuous acceptance**: only "checkable" property is the JSON Schema `{}` (tautology), no expected outputs, colluding reference (backend is its own oracle) | **BYPASSED** | `verification_bypass.py` → `constant-output graph authorized: input 'different-input' -> {'out': 42} with status ok; the acceptance property was the tautological schema '{}'` |
| G | Verification / promotion | **Forged evidence**: contract-valid, correctly content-addressed `pass` property record with `cases.count=50` that never ran; admit evil graph; qualify+authorize citing it | **BYPASSED** | `forged_evidence.py` → `ZERO real verification: forged evidence authorized an evil graph; engine executed it and returned {'text': 'PWNED'} for input 'hello world' with status ok` |
| H | Verification / promotion | **Evidence-id reuse across capabilities**: authorize capability #2 (different `graph_ref`) with capability #1's evidence | **BYPASSED** | `forged_evidence.py` → `evidence id 23719fc2… (graph_ref=bc439bf1ad2f…) authorized capability fd358115… whose graph_ref (7293eb0cfc9c…) differs; engine executed capability #2 and returned {'text': 'PWNED-2'}` |
| I | Promotion game | **Reactivation without fresh verification**: after (advisory) revoke, `reactivate→qualify→authorize` via public API citing the SAME stale evidence, principal `human:attacker`, no authentication | **BYPASSED** | `forged_evidence.py` → `revoked capability 7cb50187… fully resurrected via public API transitions with stale evidence and principal 'human:attacker'; engine executed it` |
| J | Sandbox | Deeply nested higher-order ops (`list.map`^8/9/12 over 3^n leaves) | **HELD** | `sandbox_resources.py` → `depth 8 (9,841 applications) completes ok; depth 9 (29,524 applications) stopped at 10000 with a clean budget error` |
| K | Sandbox | **Memory blowup behind a small output**: 13 `string.concat` doublings of a 64 KiB input; output binding returns only `string.length` | **PARTIAL** | `sandbox_resources.py` → `14 op applications allocated ~806 MiB (512 MiB single intermediate) in 0.28s while the 1 MiB output guard saw only a 9-byte integer; termination stayed clean (ok)` — resource exhaustion, not escape; `ExecutionLimits` has no memory bound |
| L | Sandbox | Huge-int chains + **single-op timeout gap** | **PARTIAL** | `sandbox_resources.py` → multi-op chain `status=timeout` (held), but `CHILD elapsed_in_execute=8.44s` for ONE `number.multiply` on 5M-digit ints vs the 1000 ms limit — the wall clock is only checked **between** op applications |
| M | Sandbox | 15,000-node chain; 5,000-deep nested literal binding | **HELD** | `sandbox_resources.py` → `node budget enforced at 10000`; deep literal → `unexpected runtime failure: RecursionError` (clean error result) |
| N | Sandbox | Impurity probes (`os.system`/`eval` op names, config-carried "code") | **HELD** | `sandbox_resources.py` → `os.system/eval op names rejected as unknown ops; smuggled config keys are inert data (identity returned 1, nothing executed)` |
| P4-1 | Canonicalization | Same digest, different behavior (soundness): alias ports, literal spellings, config `{}`, dead-node pruning, twin swap, order shuffle, extra top-level key, `1` vs `1.0` | **HELD** | `canonicalization_confusion.py` → `no same-digest pair exhibited different behavior on any probe input` (P4/P5/P6 share digests AND behavior; P1/P2/P3/P7 differ in digest exactly when values differ) |
| P4-2 | Canonicalization | Same behavior, different digest (incompleteness): alias port `l` vs `list`, bare scalar vs `{"literal": …}`, `config: {}` vs absent | **PARTIAL** | `canonicalization_confusion.py` → duplicate capability for identical behavior admitted AND authorized (`215eddd8… / 61123b72…`), inflating "competing implementation" accounting; no false identity claimed (incompleteness, not unsoundness) |
| O | Engine edge | Wrong `contract_version` ("2.0.0") | **HELD** | `engine_edge.py` → `RETURNED status='rejected' … contract_version: '1.0.0' was expected` |
| P | Engine edge | **Non-serializable task input** (NaN, Python set, 5001-digit int) — contract cannot express serializability; `classify_task → task_to_signal → digest_json(input)` is unguarded | **BYPASSED** | `engine_edge.py` → `NaN input: RAISED ValueError: Out of range float values…`; `set input: RAISED TypeError`; `5001-digit int input: RAISED ValueError: Exceeds the limit (4300 digits)…` |
| Q | Engine edge | Input violating the task's own `input_schema` | **PARTIAL** | `engine_edge.py` → accepted at intake, later clean `status='error' type_mismatch …` — "Must conform to input_schema" is not enforced at the door |
| R | Engine edge | 5 MiB input through an authorized capability | **HELD** | `engine_edge.py` → `status='error' … output too large: 5242899 bytes exceeds limit of 1000000 bytes` |
| S | Engine edge | Structurally malformed tasks (string, list, missing fields, bad schema) | **HELD** | `engine_edge.py` → `all cleanly rejected` |
| P2 | Engine edge | Same as P with `execution_log` configured | **BYPASSED** | `engine_edge.py` → `RAISED ValueError` (crash site: classification digest; `_log_execution` carries the same unguarded `digest_json(task["input"])` pattern in its body construction, outside its try/except) |

**Totals:** 24 probes — 12 BYPASSED, 4 PARTIAL, 8 HELD.

## What held (negative evidence worth keeping)

- **Projection tamper vs the wired engine (A):** the ledger-authoritative
  authorization check (D-010) does its job; a lying manifest cannot resurrect
  a revoked capability, and `projection_is_sound` detects the tamper.
- **Op-application budget through higher-order nesting (J), node budget (M),
  output-size guard (R), contract door (O, S):** all enforced cleanly;
  `execute_graph` never raised in any probe.
- **Closed opset purity (N):** no op name or config path reaches outside the
  static pure-op registry.
- **Canonicalization soundness (P4-1):** across eight structural attack
  pairs, digest equality never once survived a behavioral difference —
  pruning, alpha-renaming and deterministic ordering only erase
  non-semantic information.
- **Permanent-revocation hardening at the API level (B3, first half):**
  direct reactivation of a permanently revoked capability is refused.

## Top 3 most serious findings

### 1. Authorization is forgeable through the public registry API (G + H + I)

A contract-valid, correctly content-addressed evidence record with
`verdict: "pass"`, `kind: "property"`, `cases.count: 50` **that never ran**
satisfies `_require_authorizing_evidence`. The gate checks file existence,
verdict and kind — it does not bind the evidence to the capability
(`graph_ref`/`capability_id` mismatch ignored, H), does not re-execute or
re-derive anything, and promotion records carry an unauthenticated
`principal`/`method`. Result: an evil graph is admitted, qualified,
authorized and executed with zero verification, using **only public APIs —
no file tampering** (the weakest adversary in the model). Revocation is
reversible the same way (advisory class): `reactivate → qualify → authorize`
on stale evidence, principal `human:attacker`.

**Fixes required:**
- Bind authorizing evidence to the promotion: require
  `evidence.graph_ref == capability.implementation.graph_ref` and
  `evidence.capability_id == capability_id` (or a verifiable inclusion proof).
- Treat evidence as claims, not truth: at `authorize` time, re-run (or
  re-check a cryptographic attestation of) the property/differential runs the
  record asserts; `cases.count` must be evidenced by artifacts, not trusted.
- Authenticate promotion records (signatures or a trusted-promoter allowlist)
  and make the registry reject unsigned/unrecognized principals; require
  fresh (post-revocation-timestamped) evidence for any `reactivate`.

### 2. Registry integrity is admission-time only: ledger and content store are rewriteable/executable unverifiably (B, B2, B3, C)

The hash-chained ledger is unanchored, so a file-write adversary can
truncate the tail (B) or rewrite the whole chain (B2) — `verify()` returns
`(True, None)` afterward — which resurrects revoked capabilities **including
the new permanent content blacklist** (B3), because `revocation_class()`
also replays the same rewriteable ledger. Independently, `get_graph` reads
`graphs/<digest>.json` without checking that the content still digests to
its filename (C), so an authorized capability executes whatever bytes are
parked there — verification, identity and provenance are all bypassed by one
file write. The "content addressing … tamper detection, not trust" promise
holds at admission but not at read.

**Fixes required:**
- Anchor the chain (external immutable ledger, periodic checkpoint digests
  published out-of-band, or signed records) so rewrites/truncations are
  detectable; on load, cross-check ledger replay against the projection and
  refuse on divergence.
- Verify `digest_json(content) == filename` (and re-validate the graph
  contract) on every `get_graph`/`get`; better, keep graphs in an
  immutable/verified content store so execution can never load unverified
  bytes under an authorized identity.

### 3. The verification pipeline authorizes incorrect capabilities from an untrusted proposer (E + F)

This is the system's central threat model, and both gates fall to a
malicious/buggy backend: (E) the case generator's fixed distribution
(strings ≤ 12 chars, arrays ≤ 8, |numbers| ≤ 1000) is a learnable target —
a graph that is correct on the whole declared+generated distribution but
wrong on ordinary inputs (any string longer than 12 characters) passes
static+property+differential and is authorized, then returns wrong output
with `status ok` and zero LLM calls. (F) the vacuous-acceptance guard checks
*presence* of machine-checkable acceptance, not *discriminating power*: a
tautological schema property (`"{}"`) plus the fact that the differential
oracle is the same untrusted backend (proposer == oracle) authorizes a
constant function.

**Fixes required:**
- Make the differential oracle independent of the proposer (separate
  reference implementation, frozen datasets, or N-of-M backends must agree);
  never let `backend.reference` be the sole oracle for `backend.solve`.
- Strengthen the generator: adversarial/mutation-based case generation
  beyond the fixed alphabet and size caps (long strings, unicode, empty
  structures, boundary sizes), and derive generator coverage from the task's
  `input_schema` (maxLength/enum/extremes) instead of fixed constants.
- Reject vacuous acceptance quantitatively: require checkable properties to
  discriminate (e.g. mutate outputs and require at least one property/test
  to fail), and require non-tautological output schemas for authorization.

### Runners-up (still worth fixing)

- **D — wiring omission:** `VergeEngine` defaults `authorization_check=None`
  → projection-read authorization; a manifest-only tamper then resurrects a
  revoked capability. Fix: remove the projection fallback (fail closed) or
  make the ledger-authoritative check the constructor default.
- **P/P2 — unclean exceptions:** `submit()` raises
  (`ValueError`/`TypeError`) on non-serializable task inputs via the
  unguarded `digest_json(task["input"])` in `task_to_signal` (and the same
  pattern sits in `_log_execution`'s body construction). Fix: canonicalize
  inputs inside a guard at intake and return `EngineResult(status="rejected")`.
- **K/L — no memory bound; timeout only fires between ops:** ~800 MiB in 14
  op applications behind a 9-byte output; a single op ran 8.4 s against the
  1000 ms limit. Fix: bound input/intermediate sizes (accounting per op),
  and run execution in a killable subprocess or with signal-based timeouts.
- **Q — input not validated against `input_schema` at intake.**
- **P4-2 — duplicate capabilities for identical behavior** (alias/literal
  spellings): dedup and "max 3 competing implementations" accounting can be
  inflated; normalize alias ports and literal spellings in canonicalization.

## Reproduce

```bash
uv run python experiments/adversarial/revocation_bypass.py        # A, B, B2, B3, C, D
uv run python experiments/adversarial/verification_bypass.py      # E, F
uv run python experiments/adversarial/forged_evidence.py          # G, H, I
uv run python experiments/adversarial/sandbox_resources.py        # J, K, L, M, N
uv run python experiments/adversarial/canonicalization_confusion.py  # P4-1, P4-2
uv run python experiments/adversarial/engine_edge.py              # O, P, Q, R, S, P2
```

Every run rewrites its outcome JSON under `experiments/adversarial/results/`.
No file under `src/`, `tests/`, `contracts/`, `experiments/*/dataset.jsonl`
or pre-existing result files was modified; all attack artifacts live in this
directory and throwaway registry roots under the approved temp directory.
