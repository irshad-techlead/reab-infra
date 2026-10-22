# Cluster network-policy activation review

21 October 2026. **Applied after explicit user approval for controlled rollout.** The pre-change inventory below records the disabled state that prompted the approval. The existing self-managed VPC CNI is `v1.21.1-eksbuild.1`, with `NETWORK_POLICY_ENFORCING_MODE=standard`. Its controller ConfigMap and agent both explicitly disable network policies. No dashboard PolicyEndpoint resources exist. Agent presence alone is insufficient evidence of isolation.

The approved change sets `enable-network-policy-controller=true` in `kube-system/amazon-vpc-cni` and `--enable-network-policy=true` on the existing `aws-eks-nodeagent` container. It preserves images, IAM identity, IPAM settings, startup mode and the existing rolling-update strategy. The patch examples are under `manifests/analytics-pilot/routing/`; no normal dashboard apply enables this cluster-wide setting. [AWS self-managed setup](https://docs.aws.amazon.com/eks/latest/userguide/cni-network-policy-configure.html)

## Existing policy impact

| Namespace | Existing policies | Expected effect once enabled |
| --- | --- | --- |
| `flux-system` | allow-egress, allow-scraping, allow-webhooks | Permit all egress, same-namespace ingress, metrics on 8080 from other namespaces and ingress to the notification controller. Check reconciliations, sources, metrics and webhooks. |
| `redis-production`, `redis-staging` | redis | Allow ingress on 6379 and all egress. Current selected Redis pods expose only 6379. Check backend/cache/queue clients and existing health monitoring. |
| `gorse-redis-production`, `gorse-redis-staging` | gorse-redis | Same 6379/all-egress pattern. Check recommendation clients and Redis authentication. |
| `production`, `staging` | meilisearch-private | Only backend pods in the same namespace may reach selected Meilisearch pods on 7700. Check backend search and inventory all direct search clients before rollout; any other direct client must receive a separately justified allow rule. |
| `dashboard-analytics-staging` | Six new policies | Enforce the intended default deny, DNS, TLS dependencies, gateway ingress and relay-to-outbox path. Prove both allowed and denied connections with controller-owned validation Jobs. |

Nine pre-existing policies outside the dashboard namespace will become active. Other pods without a selecting policy retain their existing default behavior. This affects production network paths, so the staging-only rollout does not apply it automatically. Existing selectors and configured clients were inspected. The live acceptance evidence below covers the tested paths; it does not replace a full application regression or load test.

The current Pod configuration inventory found direct Meilisearch configuration only on production/staging backend pods and one staging content-visibility migration Pod sharing the backend environment. The configured host is the same-namespace `meilisearch:7700`; no credentials were printed. Backend labels match the existing allow rule. Any future migration Job that actually contacts Meilisearch needs an explicit trusted source label/rule; inheriting a secret alone is not network authorization. Current Redis Pods expose only port 6379, so their existing rule does not block a separate exporter port on these Pods.

## Controlled application and verification

1. Capture baseline readiness, backend health/search/cache/recommendation checks and Flux reconciliation. Inventory Meilisearch connection hosts from each controller's approved secret/config key sets without printing private values. Resolve any legitimate client outside the backend selector before continuing.
2. Confirm operator access and a rollback session. Patch the ConfigMap with `network-policy-controller.patch.yaml.example`, then strategic-merge patch the DaemonSet with `network-policy-agent.patch.yaml.example`. Observe its rolling update and node/CNI health. Do not replace CNI images, reset IPAM configuration or change standard mode to strict in this change.
3. Verify PolicyEndpoints are generated and agent readiness is healthy. Run namespace-owned Jobs proving DNS, collector-to-state, processor-to-ClickHouse, API-to-report/state and gateway-to-collector access; prove denial of unrelated-namespace access, raw-store access and IMDS. Repeat baseline production/search/Redis/Flux checks before authorizing dashboard ingress.
4. If existing service checks regress, immediately restore both controller/agent settings to false, observe the DaemonSet rollout and verify service recovery. Keep collection/report flags off. Do not remove existing policies as a workaround.

The live dashboard preflight must check enabled controller/agent settings and PolicyEndpoints, not merely the presence of the agent container. A failed or unapproved network gate keeps application workers and public collection off. TLS, scoped credentials and SGs are additional boundaries; they do not establish that namespace policies are enforced.

## Applied evidence — 21 October

Both settings are now true; the rolling DaemonSet update completed with every agent Ready and all fifteen expected PolicyEndpoints present (nine existing and six dashboard). New general nodes also inherit the enabled configuration. No CNI image, IPAM setting, enforcement startup mode or existing policy was replaced.

- Production/staging backend Redis PING returned PONG and Meilisearch health returned HTTP 200/available before and after rollout. Redis/gorse-Redis StatefulSets, search, application deployments and Flux reconciliations remained Ready. HPA changes were observed independently of this rollout.
- Controller-owned Jobs passed all ten network assertions: internal dashboard database connections allowed; metadata endpoint blocked; unrelated staging connections to all three dashboard databases and private search blocked; Envoy-namespace collector connection allowed; unrelated collector connection blocked. The existing staging backend could reach report SQL/Valkey and could not reach raw ClickHouse. Probe Jobs were removed.
- `check-pilot.py staging --activation --live --overlay manifests/analytics-pilot/staging-validation` passed with all seven ExternalSecrets Ready. Actual probes are still required after network changes; PolicyEndpoint presence alone is insufficient. `network-probes.py` previews by default and repeats owned Jobs only with `--execute` and a reviewed immutable image.
- Separately, Prometheus had 4,940 previous crashes because its 10-GiB volume was full. The PVC was expanded to 20 GiB, retention bounded at 12 GB, and readiness recovered. This adds approximately $0.88/month at the checked gp3 price. Existing Slack receivers remain present; their webhook now comes from a private Kubernetes Secret, and the new SNS receiver is in the generated configuration. Email receipt is pending subscription confirmation.

Rollback remains available by changing only the two approved settings back to false, observing the DaemonSet rollout and repeating the baseline service checks. No rollback was needed. Public analytics flags and all four application deployments remain off.
