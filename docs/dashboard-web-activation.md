# Dashboard staging web activation

22 October 2026. These changes prepare the owned staging web pilot. Collection remains disabled until the matching backend, web and infrastructure revisions pass deployment checks. Production application and database activation is outside this release.

## Admission and cost

Collection now requires a dated reconciliation instead of the legacy `analytics:budget:ready:YYYY-MM=1` switch. The record contains the environment, current month, provider observation times, AWS and BytePlus monthly forecasts in integer nano-USD, hashes of private source evidence, the tax/recovery reserve and the variable ledger value at reconciliation. Observations may lag at most 72 hours; admission expires within 24 hours of checking. Missing, malformed, expired or cross-environment evidence closes issuance and collection readiness. Forecast plus reserve must be below $180 before admission; variable reservations cannot exceed the remaining $200 envelope or the configured smaller ceiling. These are forecast controls, not a provider-enforced invoice cap.

The trusted `budget-reconcile <file>` maintenance command requires `ANALYTICS_BUDGET_MAINTENANCE_ENABLED=true`, `ANALYTICS_BUDGET_PROFILE=pilot200` and a global collection pause. Supply its Redis URL from the privacy Secret's selected `ANALYTICS_BUDGET_REDIS_URL` key. It writes an immutable private TOS audit record before atomically publishing the expiring reconciliation, and refuses a changed ledger. It does not unpause capture. Do not mount that operator URL in the API, collector, relay, processor or retention job. Test budget fixtures are synthetic and must never initialize a live ledger.

For the first owned staging exercise, use at most 500 client batches/day, 100 core batches/day, 1,000 batches/month and a $1 variable reservation ceiling. Reconcile the entire additional footprint, including the running node, disks, snapshots, queue endpoint, logs, secrets, notifications, transfer and tax; do not extrapolate these pilot caps into a capacity claim.

AWS's `Project` cost allocation tag was activated on 22 October. Historical unallocated charges and delayed provider rows are unknown, not zero. BytePlus billing was accessible, but a query for the dashboard bucket returned no allocated rows. Use measured inventory and conservative forecasts with those limitations recorded; refresh evidence before admitting traffic.

## Erasure and correction

`erase-subject <file>` supports actor, creator, content and individual canonical event identities. Use an explicitly owned synthetic fixture ID for acceptance. A real account deletion requires both actor and creator controls. Correction retracts an erroneous event identity, then emits a separately authorized corrected event with a new ID; it does not edit authoritative facts in place.

Before running erasure, disable issuer/capture/server-event flags, suspend publishing and retention, stop collector/relay/processor/report workers, and verify that in-flight producers have stopped. Then set `ANALYTICS_PRIVACY_MAINTENANCE_ENABLED=true`, `ANALYTICS_PRIVACY_INPUTS_QUIESCED=true`, `ANALYTICS_COLLECTION_ENABLED=false` and the maintenance role. The quiescence flag is an operator attestation, not an automated deployment check.

The command pauses collection and blocks reporting through a durable SQL journal. It writes the durable tombstone and ban before scanning. Work is bounded by pages, bytes and time, with one SQL checkpoint per control. Exit code 2 means the scan is incomplete: resume with the identical input until it succeeds. Never clear the privacy journal or manually reopen the report gate to bypass a pending operation.

Shared raw batches are rewritten privately and immutably with unrelated events preserved. A durable pointer redirect precedes physical deletion, so delayed queue messages resolve to surviving events or a trusted empty acknowledgement. Original acceptance time remains fixed. Versioned or suspended-versioning buckets are rejected; the raw-events lifecycle must be enabled, unfiltered and at most 90 days. Tombstones must outlive raw events. The command verifies deletion and physically removes matching analytical facts and obsolete report materializations. It clears SQL results, pagination items, refresh seeds, projections and storage accounting in the gate-opening transaction. Collection remains paused after success.

The separate `expire-archives` job deletes old accepted-date raw partitions so rewriting cannot renew retention. Day partitions have up to one UTC day of grace after 90 days. The job has separate SQL/BytePlus identities and no control-write, ClickHouse, Redis, core DB, cloud role or Kubernetes API access. It starts suspended; periodic bounded progress must be checked before activation.

Restore all three stores from the same reviewed backup set with collection and reports closed. Restore durable subject bans and event retractions before replay or report access. Re-run physical erasure against the recovered stores using a new dated control for previously erased subjects, complete all scans, rebuild fresh projections and verify isolation before re-admission. Backups may retain erased bytes until their approved backup expiry; access remains restricted. Automated account-deletion hooks and large-scale aggregate correction remain production release work.

## Web rollout

The existing authenticated `GET /users/dashboard/capabilities` now returns account-scoped report availability. When automatic refresh is enabled, only owners in `DASHBOARD_REFRESH_ALLOWED_OWNERS` receive `enabled=true`. The web uses that response before mounting measured Overview, Analytics, Audience or Revenue screens; excluded accounts retain their existing dashboard. Admission lookup failures show a retry state and cannot open the measured path.

`DASHBOARD_STAGING_WEB_TEST_ENABLED=true` is an explicit GitHub build variable for protected staging builds. It compiles `NEXT_PUBLIC_ANALYTICS_COLLECTION_ENABLED` and `NEXT_PUBLIC_CREATOR_DASHBOARD_REPORTS_ENABLED`; feature branch images force both false. Staging build tags include the workflow run and attempt, avoiding replacement of an image when only the build setting changes. Core issuer and report cohorts remain authoritative.

The SDK sends bounded `client.diagnostics` counters at most once per minute when changed and every five minutes otherwise. Retries retain the same diagnostic ID and payload. Storage failures allow one ephemeral diagnostic through the normal authorized collector. Diagnostics contain an ephemeral session ID and bounded counters, without content context or bearer credentials. Account changes reset queue-drop accounting. These client-asserted counters are operational hints; do not sum cumulative values across sessions or use them as creator KPIs.

## Deployment and evidence

1. Merge the three matching changes and verify their CI. Pin the new immutable backend image before enabling its new maintenance commands; the old validation image does not contain them.
2. Keep application flags false and all capture/publishing workloads stopped. Add missing Secret fields without rotating existing values. Explicitly upgrade only the exact previous BytePlus privacy/processor policies and create the dedicated retention identity in the existing account. The operator script rejects unrelated policy drift.
3. Apply `report-store.sql` and `privacy-runtime-grants.sql` as the isolated database schema owner. Existing PVC initialization is not rerun automatically. Deploy the new Valkey ACL and ClickHouse privacy role, verifying stores separately. The retention job selects only its own fields from the existing privacy Secret; it never receives the whole Secret.
4. Verify the eighth ExternalSecret, all selected key names, TLS/deny probes and quota bounds. The 11-pod quota covers seven services plus four overlapping scheduled jobs. Backups suspend publishing and retention, drain active jobs, and restore their recorded schedules only after stores are ready.
5. Run the physical erasure, correction, restore and retention probes against disposable owned fixture IDs. Reconcile real provider evidence, test collector readiness and confirm the staging alert route. Enable the existing collector route and one bounded viewer/creator cohort only after these checks.
6. Run [web acceptance](dashboard-web-acceptance.md): real browser action → private raw batch → canonical facts → automatic source snapshot → projection → ready owner-scoped report. Compare expected and observed counts, duplicate replay and account isolation; remove owned fixtures afterward. Mobile handoff follows this live proof.

Local verification passed 171 backend tests before the final capability HTTP case, 48 web tests, full web TypeScript checking, real Chrome queue bounds/isolation, and 13 infrastructure policy/backup tests. Backend build and migration discovery passed; backend TypeScript still reports 277 existing diagnostics, none in changed files. Four opt-in TLS security cases remain separate from this local run. Live browser acceptance is still pending.

The temporary Prometheus drill reached Alertmanager and SNS; SNS reported one successful notification delivery. It also exposed staging alerts falling through to the production Slack routes. The infrastructure change excludes the staging namespace from those Slack routes. The drill rule was removed; repeat the effective-route check after deployment. Provider delivery metrics do not confirm that a human opened the email.
