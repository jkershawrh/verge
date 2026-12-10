# DESIGN — Multi-writer ledger safety (closes R-21)

Status: PROPOSAL (design only — no implementation in this document).
Owner: principal. Closes R-21 (RISK_REGISTER.md:25) and DEPLOYMENT.md
blocker 5's cross-process clause (DEPLOYMENT.md:129-134). Preserves the
hermetic local default (D-002, DECISION_LOG.md:17-24) and the
ledger-as-source-of-truth rule (D-010, DECISION_LOG.md:194-199).

## Purpose

`HashChainLedger.append` is read-all-then-rewrite-whole-file
(ledger/chain.py:80 — `records = list(self.iter_records())`;
chain.py:99-101 — existing bytes + new line replaced atomically). The
gateway's per-process `threading.Lock` (gateway.py:1897) makes ONE process
safe — the pre-lock evidence measured silent record loss (12/9/11 of 16
records in three runs, R-21; the loss mechanism is pinned in
tests/unit/test_gateway_mutation_lock.py:1-22). Two PROCESSES sharing one
`VERGE_ROOT` — or a multi-pod HA deployment of the pilot pattern — still
interleave: both read the same bytes, both `os.replace`, the last write
wins, records vanish, and the hash chain verifies afterwards (chain
re-computation survives a full rewrite; attacks B2/B3,
experiments/adversarial/REPORT.md:29-30). A lost **revoke** is authority
corruption: content stays executable with a clean-looking ledger
(AGENTS.md:52 — "a revoked capability must be impossible to execute" — is
violated by record loss, not by tampering).

This design is decision-ready: three prongs, phased, each independently
valuable and reversible, ending at the ARE-anchored ledger
(src/verge/ledger/are.py; R-07 closed, EVIDENCE_REGISTER row 35) as the
sole-authority writer for multi-replica deployments — WITHOUT abandoning
the JSONL hermetic default.

## Requirements (numbered, testable)

- **MW-1 (loud single-writer).** A process that constructs a WRITER
  registry over the default JSONL ledger acquires an exclusive writer
  registration at startup (lock file under the ledger dir). Failure to
  acquire is a typed startup error naming the holder (pid, boot time) —
  the second process never silently corrupts. Read-only usage (execution,
  `authorized()` replay, engine bootstrap — engine.py:170-192) requires no
  writer registration.
- **MW-2 (startup integrity).** Every registry boot (writer or reader)
  verifies the chain (`HashChainLedger.verify`, chain.py:136-177) AND
  cross-checks projection-vs-ledger (`projection_is_sound`,
  engine/projection.py:34-40) for authorized-status capabilities;
  divergence refuses to serve authority (the REPORT.md fix list: "on load,
  cross-check ledger replay against the projection and refuse on
  divergence").
- **MW-3 (append-time cross-process serialization).** `HashChainLedger.
  append` additionally holds a per-append exclusive file lock on a sidecar
  `.append.lock` for the whole read-modify-write critical section —
  process-level serialization with the SAME crash-atomicity guarantees
  (tmp + os.replace + fsync, chain.py:104-119) as today.
- **MW-4 (ARE sole-writer mode).** A multi-replica deployment configures
  `AreLedger` as the injected ledger (the existing one-argument seam,
  store.py:148-150; CapabilityRegistry(root, ledger=AreLedger(...)), R-07).
  In this mode: authority-critical reads are FRESH (see RD-1), concurrent
  appends never lose records (server-side Postgres serialization), and a
  replica bootstraps its projections by ledger replay per D-010.
- **MW-5 (mode precedence is fail-closed).** A deployment declaring more
  than one writer replica while the ledger resolves to the JSONL chain
  refuses to boot (config contradiction = refuse, not warn). The
  single-replica pilot pattern remains legal on JSONL.
- **MW-6 (revocation never lost — the acceptance property).** In every
  supported mode, after N concurrent revoke/authorize/qualify appends from
  all writers, replay shows exactly the N records (no loss) and a revoke
  that was acknowledged to its caller is visible to `authorized()` on
  every subsequent read (store.py:331-346).

## Design

### (a) Single-writer constraint made loud (JSONL default — phases 1-2)

- **Process-lifetime writer registration.** `root/ledger/.writer` created
  with `O_CREAT|O_EXCL`, containing pid + monotonic boot stamp; torn-down
  via `atexit` + stale detection (pid-liveness check re-using
  `/proc`-free, `os.kill(pid, 0)` semantics; a stale registration from a
  crashed holder is reclaimable — crash-recovery is pinned by test T3
  below). Creation is the MW-1 gate; it composes with, and never replaces,
  the in-process lock (the in-process lock protects threads; this protects
  processes).
- **Startup cross-check (MW-2).** Today the chain verify exists but is
  only called by tests; projection cross-check exists
  (projection.py:34-40) but is not wired at boot. Boot order: verify chain
  → replay status (store.py:331-346 semantics) → for each capability whose
  replayed status differs from its projection file, REFUSE authority
  serving with a typed error (do NOT auto-repair at boot in v1: an
  operator must see the divergence — auto-repair could launder a B-series
  rewrite as a "repair").
- **Advisory choices rejected honestly:** documented-only invariants
  (DEPLOYMENT.md:129-134 currently relies on prose) are insufficient — the
  pilot's own history shows pods get scaled by operators, not documents.
  `fcntl.flock` alone was considered and rejected as the PRIMARY mechanism
  (NFS-backed PVCs make flock semantics unreliable); `O_EXCL` creation +
  liveness probes is coarse but portable. flock survives as the per-append
  MW-3 belt where the filesystem supports it; on filesystems where flock
  is a no-op the MW-1 registration remains the braces.
- **Coverage bonus, stated honestly:** tokens.json (auth.py:58-59
  whole-file rewrite per issue) and the domain provisions share the exact
  cross-process hazard the mutation-lock docstring lists
  (test_gateway_mutation_lock.py:3-9). They are NOT ledger-backed, so prong
  (b) does not cover them — the MW-1 process registration does (one
  process = one writer for ALL mutable state under the registry root).
  That is why MW-1 is a REGISTRY-LEVEL registration, not a
  ledger-internal detail.

### (b) ARE-anchored ledger as sole-authority writer (multi-replica — phase 3)

The adapter (ledger/are.py) is already interface-complete (append /
iter_records / verify / __len__, are.py:45-117) and live-proven (round-trip,
chain-verify, full admit→qualify→authorize→revoke lifecycle with
ARE-anchored authority replay on persistent state, EVIDENCE row 35;
tests/integration/test_are_ledger.py). What it needs to become the SOLE
authority writer:

1. **Writes go through ARE end-to-end.** `update_authority` already
   appends BEFORE rewriting the projection (store.py:445-458) — the
   correct order: an append failure leaves projections untouched, and a
   projection-write failure leaves authority correct because
   `authorized()` is ledger-authoritative (store.py:331-346). This
   ordering is a load-bearing existing property; the design only adds a
   boot-time projection repair-by-replay (D-010: these files are
   rebuildable projections).
2. **Idempotency is already correct:** `record_id` passes as ARE's
   idempotency key (are.py:73), so a client retrying a crashed append
   cannot double-write — the ONE property the JSONL chain lacks because
   its retry story is "re-read the whole file".
3. **Reads: fresh-read on authority-critical paths (RD-1).** The adapter
   caches query results per instance (are.py:63, 100-117) — in single-
   writer use that is a benign cache; in multi-replica use a stale cache
   means replica B may serve `authorized()` after replica C appended a
   revoke. Design: `AreLedger` gains a tip-check on authority-critical
   reads (`authorized()`, `revocation_class()` — store.py:331-346,
   461-476: compare cached tip against server tip; on mismatch, drop the
   cache and replay). Cost: one metadata RPC per authority read — bounded
   by a tip version number ARE already maintains per entry type.
4. **Replica bootstrap by replay.** A new (or restarted) replica rebuilds
   projection state by replaying the ARE ledger — exactly the
   persistent-state replay already proven in test_are_ledger.py, promoted
   from "test evidence" to "boot protocol", plus the MW-2 cross-check run
   against local projection files.
5. **Residual named up front (R-07's own residual, RISK_REGISTER.md:11):**
   the local ARE deployment is single-node Postgres. Multi-REPLICA VERGE
   on single-node ARE serializes correctly but inherits single-node
   availability — VERGE must not advertise HA until ARE itself is HA
   (HA Postgres + receipt anchoring). DEPLOYMENT.md presents anchored mode
   as "ready" (DEPLOYMENT.md:15); this design adds the residual sentence
   the deployment doc lacks.

**What does NOT change:** the store's legal-transition table and gates
(store.py:52-68, 367-572) — concurrent legal-transition attempts from two
replicas can both observe `qualified` and both append `authorize`; the
records both SURVIVE (the core win: observed-duplicate, never lost) and
replay resolves to the same final status (store.py:340-343 — last record
wins). Duplicate-but-consistent records are benign noise; the DANGEROUS
interleaving (revoke racing authorize) resolves to whichever record is
later in the server-side serialization — visible in the ledger, auditable,
not silently discarded. Narrowing that window further (conditional append
by expected-prev-status) is deliberately out of scope: it would re-invent
transactional CAS that Postgres should own if it ever becomes a measured
problem.

### (c) Registry / engine / gateway wiring changes

- registry: injected-ledger seam unchanged (store.py:148-150); adds the
  MW-1 registration + MW-2 boot check; `HashChainLedger` adds the MW-3
  append lock internally. No engine code changes — authorization reads go
  through the registry (engine.py:194-200; D-009 insulation holds).
- gateway: `mutation_lock` (gateway.py:1897) STAYS even in ARE mode — it
  also serializes tokens.json and domain writes (not ledger-backed);
  in ARE mode it is redundant-for-the-ledger but load-bearing for the
  rest. Documented as belt-and-braces in the lock's comment block.
- wiring: `VERGE_LEDGER=jsonl|are` (default jsonl) +
  `VERGE_WRITER_REPLICAS=N` (default 1) resolve the ledger instance and
  enforce MW-5 precedence at build time (wiring.py:113-152 is the site;
  env resolution happens in wiring, never in the engine, per D-020's
  engine-reads-no-env discipline).
- DEPLOYMENT.md: the blocker-5 prose (DEPLOYMENT.md:129-134) becomes the
  enforced invariants (MW-1/5) plus the ARE mode runbook.

## Reuse map

| Component | Class (INTEGRATION_MATRIX.md) | Use |
|---|---|---|
| are-immutable-ledger | REUSE-DIRECT (L7/L9 row) | sole-authority writer for multi-replica; Postgres serialization + V3 canonical hashes + role-verified no-UPDATE/DELETE (R-07, row 35); ARE Python SDK adaptation already shipped in ledger/are.py |
| shared-enterprise-memory | ADAPTER (pattern) | ledger-as-source-of-truth + rebuildable projections — already adopted (D-010); boot-repair-by-replay extends the same pattern |
| HashChainLedger | in-repo (D-002) | stays the hermetic default; gains loudness, not new capabilities |
| Postgres/ARE HA | external | NOT built here — R-07 residual; phase 4 is blocked on it and says so |

## Test strategy (existing mutation-lock tests generalized to process level)

- **T1 (red today — the R-21 pin).** Two REAL subprocesses (spawn, not
  threads: the threat is process interleaving) each append a scripted
  sequence of promotion records to one shared tmp `VERGE_ROOT` via a
  minimal `python -m` harness. Assert 2N records survive and the chain
  verifies. Red against today's tree (loss mechanism per
  test_gateway_mutation_lock.py:1-22), green after MW-3. Hermetic: local
  tmp dirs only, no network.
- **T2 (MW-1).** Second process constructs a writer registry while the
  first holds the registration → typed startup error naming the holder;
  first process continues unaffected; a READ-only construction (engine
  bootstrap, engine.py:170-192) still succeeds.
- **T3 (crash recovery).** SIGKILL a writer mid-append; next boot detects
  the stale registration (pid liveness), reclaims, chain verifies
  (crash-atomicity claim of chain.py:11-14 proven under process death),
  MW-2 cross-check passes.
- **T4 (MW-2).** Tampered projection (authority.status flipped) at boot →
  authority serving refused with the divergence named (extends the
  test_projection.py family (EVIDENCE row 13b) from "detect on demand" to
  "refuse at boot").
- **T5 (MW-6, ARE mode).** Two concurrent `AreLedger.append` clients with
  the same record_id → exactly one stored record (idempotency key,
  are.py:73); N distinct concurrent appends → N records. Then: append a
  revoke on writer A, read `authorized()` on a cold-cache reader B →
  revoked (fresh-read RD-1). The existing
  test_are_ledger.py (consecutive-run persistence) is the substrate; the
  concurrency tests run only with the local ARE service up (same matrix
  condition as today, EVIDENCE register freshness note: CBT 14 with the
  service, 12 without).
- **T6 (MW-5).** `VERGE_WRITER_REPLICAS=2` + JSONL ledger → boot refusal.
- The EXISTING tests stay untouched: test_gateway_mutation_lock.py
  (thread-level, gateway.py:1897's lock) keeps pinning the in-process
  invariant; T1-T6 are additive process-level/ARE-level pins.

## Phased rollout

- **Phase 1 — loud invariant.** MW-1 + MW-2 + T2/T3/T4. Hermetic default
  behavior for single-process deployments is UNCHANGED (the registration
  is invisible to a lone process). DEPLOYMENT.md updated from prose to
  enforced invariant.
- **Phase 2 — append-time lock.** MW-3 + T1 (observed red→green). Defense
  in depth for same-host accidents (a stray script bypassing registry
  construction, e.g. an experiment runner pointed at a live root).
- **Phase 3 — ARE sole writer.** MW-4 + MW-5 + RD-1 + T5/T6; runbook +
  the test_are_ledger CBT extension. Enables >1 writer replica ONLY in
  ARE mode, single-node availability caveat stated.
- **Phase 4 — HA posture.** Blocked on ARE HA Postgres (external,
  R-07 residual); no VERGE code changes promised here — only the
  deployment doc flips when the substrate is ready.

## Reversal conditions

- If `O_EXCL` registration proves flaky on the target PVC (stale-holder
  false positives under pod eviction), fall back to flock-with-heartbeat
  as primary; if BOTH fail on the platform's storage, revert phase 1-2
  and make DEPLOYMENT blocker 5 a hard deployment-blocker again
  (multi-process forbidden, enforced by ops policy not code — and the
  register row says so honestly).
- If RD-1's tip-check RPC measurably degrades `authorized()` latency
  (it is on the hot reuse path — registry-lane execution,
  engine.py:244-262), allow a bounded-staleness window ≤
  revoke-propagation SLO, recorded as a NEW risk rather than silently
  widened — a stale-but-bounded `authorized()` is a different (and worse)
  contract than today's.
- If duplicated legal-transition records from concurrent replicas
  (prong b, allows-both semantics) churn the ledger in practice, add the
  expected-prev-status conditional append as a store-level CAS — scope
  creep only on measured evidence (COR/CBT cost discipline).

## Honest scope notes

- **This does not add tamper evidence to the JSONL chain.** Full-chain
  rewrites still verify clean locally (chain.py:18-22; B2/B3) — ARE
  anchoring remains the only answer to the file-write adversary
  (row 35), and principal signatures
  (DESIGN_PRINCIPAL_AUTHN.md) remain the only answer to forged authority
  records. R-21 is about LOSS, not forgery; the registers stay separate.
- Token-store/SAAS-state/event-file multi-writer safety is covered ONLY
  by the process-level registration (prong a), never by ARE migration —
  those stores are not ledger-backed by design.
- O(n) ledger replay on every operational decision
  (authorized/revocation_class, store.py:331-346, 461-476) remains O(n);
  indexes are out of scope but the ARE tip-check makes the cost story
  worse per-read — flagged in RD-1's reversal condition.
- No horizontal scale-out of the EXECUTION path is claimed: capability
  content is still filesystem content-addressed store (store.py:126-129);
  multi-pod execution needs replicated content storage, which no phase
  here builds.
