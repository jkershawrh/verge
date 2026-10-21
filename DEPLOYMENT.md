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
| Anchored ledger mode | `AreLedger` injection (R-07 closed, live-tested) |

## Deliberately NOT done (deployment blockers)

1. **Quotas / metering / chargeback** — cache misses cost real tokens;
   front VERGE with llm-d-fleet's admission/quota model or add per-principal
   metering before multi-user exposure.
2. **Tenant isolation** — the registry is single-tenant; `provenance.tenant`
   is recorded but not enforced.
3. **Principal authentication (R-16)** — the token gate authenticates the
   *endpoint*, not *principals*; promotion/revocation remain ops-side only.
4. **Backend authorization** — racmaas use is bounded to experiments
   (D-015). Cluster consumption needs an EnMaaS/local-vLLM backend decision
   or an explicit re-authorization.
5. **HA / capacity** — single replica, O(n) ledger replays, filesystem
   persistence (PVC). Pilot-scale only.
