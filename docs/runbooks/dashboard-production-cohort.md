# Production web cohort — preparation only

Prepared 3 November 2026. **Production remains off.** This is a 24-hour,
maximum-10-user web pilot, not a million-DAU or high-availability certification.

## Configuration and preflight

- `manifests/analytics-pilot/production-preparation/release.json` holds the
  cohort proposal, stop thresholds and required gates. Production IDs are empty;
  validate ownership in production before selecting actors and creators.
- The preparation overlay renders seven stopped workloads, suspended schedules,
  disabled collection/reports and the separate production SNS route. No live Flux
  root references it. **Do not apply it yet**: PVCs can cost money even at zero replicas.
- `routing/core-api-production.yaml.example` is an unapplied API patch using only
  production secret references and explicit off flags (which override secret values).
  Keep the legacy progress writer authoritative; progress cutover is a separate,
  drained and reconciled operation. Do not enable both writers.
- `terraform/dashboard-pilot/production.tfvars.example` remains disabled and
  reuses the observed shared SQS endpoint. Recheck subnet, endpoint policy/SGs and
  exact source/relay grants; do not change production RDS exposure as part of this plan.

Run from the infrastructure repository (Python + PyYAML, kubectl and AWS CLI):

```sh
python scripts/dashboard/production_preflight.py
python scripts/dashboard/production_preflight.py --live --budget-evidence /secure/path/production-budget.json
```

The live command reads resource metadata only, never secret values or messages.
Exit 2 means prerequisites are missing; exit 1 means invalid config or a failed
read. `activation_ready` remains false: inventory cannot approve the manual gates.

## Required before activation

1. Approve the production actor/creator lists and exact backend/web/worker image
   digests. Promote the additive core/serving/ClickHouse schemas and least-privilege
   identities before enabling their flags. The base still has review-required image
   tags; rendering successfully does not make those tags deployable.
2. Resolve capacity: staging occupies the **one permitted analytics node**. Either
   schedule its shutdown and preserve its data/shared endpoint, or approve a new
   combined budget. Do not bypass the Terraform second-node guard or share live
   staging credentials/state with production. Review a saved Terraform plan before apply.
3. Create isolated production queue/secret versions, TLS trust, API read access,
   restricted relay outbox access and BytePlus archive/control resources within
   the existing account. Verify denied access too. Do not copy staging secrets,
   history checkpoints or progress-authority records. Production history needs its own import/reconciliation.
4. Create/confirm the production SNS subscription for **mhamzariaz07@gmail.com**.
   Extend the existing Alertmanager role's policy with `sns:Publish` to only the
   production topic; retain its staging permission and IRSA identity. Exclude the
   production analytics namespace from generic Slack warning/critical routes,
   preserving other routes. Verify loaded routing plus actual firing/resolved
   delivery before admitting users. Preparation sends no email. Generic retained
   failed maintenance Jobs are informational; dedicated unrecovered failures still page.
5. Reconcile **combined** AWS + BytePlus + staging overlap + endpoint + backup,
   restore, notification and tax reserve against $200/month. Forecast + reserve
   must stay below $180 to admit collection. Include variable batch/storage usage;
   this is an admission guard, not a hard invoice cap. Use the backend's production
   `budget-reconcile` command while collection is paused, with fresh dated evidence.
   Automatic renewal is staging-only: assign an operator to renew production proof
   before its at-most-24-hour expiry and at UTC month rollover, or implement/test
   production renewal first. Expired proof must fail closed, never be extended blindly.
6. Bind only the three analytics PVCs to backup IAM; verify isolated restore,
   privacy replay and expiry. Then test normal authenticated sessions, permissions,
   duplicate/replay handling, bonus counts and event-to-section freshness. Enable
   only the reviewed web actor/creator lists; guests and mobile remain excluded.

## Observe and roll back

Watch continuously during the first hour, then review the 24-hour pilot. Stop on
queue/event-to-dashboard delay above 5 minutes, section GET p95 above 1 second,
API errors above 1%, playback regression above 5%, free disk below 20%, any
permission/count/privacy failure, or forecast + reserve reaching $180. These are
initial acceptance limits, not measured production guarantees; do not expand automatically.

Rollback order: disable client collection and server admission/core event hooks;
set the persistent collection pause using the scoped maintenance identity. Stop
report exposure if its data is unsafe. Let healthy consumers drain accepted events;
if processing is unsafe, stop them and preserve queue/archive/checkpoints instead.
Record queue age (source retention 7 days; DLQ 14 days). Suspend owned schedules,
then revert only the reviewed activation commit. Retain PVCs, snapshots, privacy
controls, counters and the shared endpoint; never purge queues or reverse additive
schemas. Keep production's existing progress authority unchanged. Before resuming,
reconcile accepted events, counts, privacy and fresh budget proof, then repeat acceptance.
