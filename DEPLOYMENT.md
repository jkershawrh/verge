# VERGE deployment status — pre-pilot artifacts

These artifacts are READY but deliberately NOT APPLIED anywhere. No
production or shared-cluster deployment exists (charter §10/§11), and the
gaps below are the reason.

## Ready now

| Artifact | Path |
|---|---|
| Container image recipe | `Containerfile` (non-root, locked deps, persistent `/data`) |
| OpenShift manifests | `manifests/openshift/deployment.yaml` (Deployment + PVC + Service + edge-TLS Route, token from a Secret) |
| MCP authn gate | `VERGE_MCP_TOKEN` required — the server **fails closed** without it; constant-time bearer check; `/health` stays open for probes |
| Anchored ledger mode | `AreLedger` injection (R-07 closed, live-tested) — single-node anchoring only, R-07's own residual; NOT HA — multi-replica authority needs the multiwriter design (`docs/DESIGN_MULTIWRITER_LEDGER.md`) |
| Hardening knobs | `VERGE_MAX_BODY_BYTES` (request-body cap, default 1 MiB, fail-closed), `VERGE_PROBE_CACHE_SECONDS` (health-probe result TTL, default 10s) — commits `f8871d9`/`49ef1a9`; `VERGE_AUTO_AUTHORIZE_WITHOUT_ORACLE` (=1/true/yes/on restores the pre-R-20 automatic authorization for oracle-less novel types — an explicit TRUST decision, default off; see D-020) — commit `c5386ca` |

**The running pilot image (`5ad229d`, validated 2026-11-20) predates the
2026-12-09 gateway and runtime hardening commits** — the route-level
authn, body caps and traversal fixes are not in it. Rebuild and roll
before trusting any internet-reachable route.

**The R-20 hold changes the onboarding flow (D-020).** After the
hardening rebuild, a novel-type qualification no longer auto-authorizes:
the submitted capability sits at `qualified` and the
governed-ai-platform validation runner must call the admin-gated
`authorize_capability` between qualification and corpus replay — or the
deployment sets `VERGE_AUTO_AUTHORIZE_WITHOUT_ORACLE=1` as an explicit
trust decision. Otherwise the replay sees zero cache hits and the gate
fails closed for the right reason.

## Building and rolling out the pilot image

The pilot namespace has **no BuildConfig** — the image is built locally and
pushed to the in-cluster registry through its external route. Verified
end-to-end on 2026-11-20 (infra01, `verge-pilot`).

**The cluster nodes are `amd64`.** On Apple Silicon (or any arm64 host) you
must cross-build, or the pod dies at start with `exec container process
'/app/.venv/bin/python': Exec format error`. Nothing in the Containerfile can
express this — it is a `podman build` flag:

```bash
# 1. Build for the cluster, tagged by commit for traceability
podman build --platform linux/amd64 -f Containerfile -t verge-gateway:$(git rev-parse --short HEAD)

# 2. Point oc at the pilot cluster explicitly — the default context may be
#    another cluster entirely, where the verge-pilot namespace does not exist.
#    Derive it; never paste a name. Two traps: oc relabels contexts on login
#    (default/… becomes verge-pilot/…), and the same cluster carries a
#    serviceaccount context that sorts first in the list and cannot
#    authenticate ("the server has asked for the client to provide
#    credentials"). Match on cluster host AND your user.
CTX=$(oc config get-contexts -o name \
  | grep 'api-ocpv-infra01-dal12' | grep 'jkershaw@redhat.com' | head -1)
REG=image-registry-external-openshift-image-registry.apps.ocpv-infra01.dal12.infra.demo.redhat.com

# 3. Log in with the oc token (never echo it)
oc whoami -t --context "$CTX" | podman login -u "$(oc whoami)" --password-stdin "$REG"

# 4. Tag and push — the tag is the commit, not :latest
podman tag verge-gateway:$(git rev-parse --short HEAD) "$REG/verge-pilot/verge-gateway:$(git rev-parse --short HEAD)"
podman push "$REG/verge-pilot/verge-gateway:$(git rev-parse --short HEAD)"

# 5. Roll the deployment to that tag
oc set image deploy/verge-gateway \
  verge-gateway=image-registry.openshift-image-registry.svc:5000/verge-pilot/verge-gateway:$(git rev-parse --short HEAD) \
  -n verge-pilot --context "$CTX"
oc rollout status deploy/verge-gateway -n verge-pilot --context "$CTX"
```

Deploy by commit tag rather than `:latest`: the deployment sets
`imagePullPolicy: Always`, so `:latest` silently changes under you and leaves
nothing to roll back to.

In the pilot, `:latest` was retagged on 2026-11-20 to the same digest as
`verge-gateway:5ad229d` (the 26-tool build that passed the gate). It had
drifted four weeks behind, so an `oc rollout undo` would have landed on a
25-tool build with no `revoke_capability`. Keep them in step, or accept that
rollback is a downgrade.

**Verify before trusting it.** A pod can be `Running` and still be wrong, so
check the tool surface, not just readiness:

```bash
# /health must report "verge":"ok"; tools/list must return the expected count
ROUTE=https://verge-gateway-verge-pilot.apps.ocpv-infra01.dal12.infra.demo.redhat.com
curl -s "$ROUTE/health"
```

**`/health` is not a credential check.** It reports `"verge":"ok"` when the
backend is *reachable*, not when the key is *accepted* — a pilot deployment
reported `verge: ok` while every model call returned `HTTP 401`. Check the
credential itself before spending a validation run on it. Compare digests, not
lengths: `oc get secret -o jsonpath='{.data.KEY}'` returns base64, so the
encoded length says nothing about the key.

```bash
POD=$(oc get pods -n verge-pilot --context "$CTX" -o name | head -1)
# must match: printf %s "$(cat ~/.config/opencode/enmaas.key)" | sha256sum
oc exec -n verge-pilot --context "$CTX" "$POD" -- \
  sh -c 'printf %s "$ENMAAS_API_KEY" | sha256sum'
```

A stale secret fails closed rather than silently: qualification errors in under
a second with `llm_calls=0` and creates no capability. If you *rotate* the
secret, `oc rollout restart` is required — `secretKeyRef` env vars are bound at
container start.

Rollback is one command: `oc rollout undo deploy/verge-gateway -n verge-pilot
--context "$CTX"`.

`VERGE_ROOT` must be `<mount>/registry` (the pilot uses `/data/registry`).
The token store is `verge_root.parent / "tokens"`, so a bare `VERGE_ROOT=/data`
makes the gateway try to create `/tokens` and fail with `PermissionError` at
the first authenticated request.

## Deliberately NOT done (deployment blockers)

1. **Quotas / metering / chargeback** — cache misses cost real tokens;
   front VERGE with llm-d-fleet's admission/quota model or add per-principal
   metering before multi-user exposure.
2. **Tenant isolation** — the registry is single-tenant; `provenance.tenant`
   is recorded but not enforced.
3. **Principal authentication (R-16)** — the token gate authenticates the
   *endpoint*, not *principals*. The `revoke_capability` /
   `authorize_capability` MCP tools are admin-gated and their promotion
   records carry the authenticated token identity (D-020) — but identity
   itself is unverified, and the deployed shared token makes every
   producer an admin. The drafted closure: `docs/DESIGN_PRINCIPAL_AUTHN.md`.
4. **Backend authorization** — racmaas use is bounded to experiments
   (D-015). Cluster consumption needs an EnMaaS/local-vLLM backend decision
   or an explicit re-authorization.
5. **HA / capacity** — single replica, O(n) ledger replays, filesystem
   persistence (PVC). Pilot-scale only. Single-writer mutations are
   enforced per process only: concurrent processes sharing one
   `VERGE_ROOT` can still lose ledger records (risk R-21) — any HA or
   multi-process step requires external serialization or the ARE-anchored
   ledger as sole writer.
