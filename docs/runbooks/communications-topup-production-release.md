# Communications and TopUp production release

This runbook releases the communications platform and its TopUp event sources
without merging the full `staging` branches. All production changes must enter
through the scoped release pull requests listed in the release ticket.

## Safety state

The first production deployment is shadow-only:

- `AUTOMATION_ENGINE_ENABLED=true`
- `AUTOMATION_DELIVERY_ENABLED=false`
- `AUTOMATION_SIGNAL_SCANS_ENABLED=false`
- `AUTOMATION_TEST_BATCH_ENABLED=false`
- `AUTOMATION_DELIVERY_ALLOWLIST_USER_IDS=0` (fail-closed sentinel)
- `AUTOMATION_GLOBAL_WEEKLY_CAP=3`
- all ten lifecycle definitions active for shadow evaluation only
- lifecycle waits restored to 24 hours, not the 2-minute staging values
- TopUp stale-payment detection remains 60 minutes on a 15-minute schedule
- TopUp traffic is gated on its TCP listener and must remain ready for 10
  seconds before a replacement is considered available

Do not enable delivery with an empty allowlist. In the backend, an empty
`AUTOMATION_DELIVERY_ALLOWLIST_USER_IDS` means that no allowlist restriction is
applied. Production therefore starts with the sentinel value `0`, which cannot
match a real user and keeps delivery blocked even if the delivery flag is
changed accidentally.

## Current pre-shadow-mode rollback images

Record these again immediately before a deployment. At the time this runbook
was added, the production overlay contained:

| Workload | Image tag |
| --- | --- |
| backend | `main-7bceada4cc1cbf30f2fd7f414bd896444598235b` |
| frontend | `main-272ba09aaa74a25d3f93c2d1bc4ee25434b3970b` |
| admin | `main-4d69cb26301570cf7760bedf7de8c8663cec48e4` |
| topup | `main-44765b014c932c994ff52d01e38c0fb5f4a34196` |

## Required preflight

1. Confirm each scoped application PR contains only the intended commits and
   passes its repository checks.
2. Run `scripts/check-communications-release.sh` from this repository.
3. Run `scripts/check-communications-release.sh --live` against the production
   cluster. Confirm the displayed context is the intended production cluster.
4. Set `BACKEND_DB_INSTANCE_ID` and `TOPUP_DB_INSTANCE_ID`, then run
   `scripts/check-communications-release.sh --snapshots`. Both automated
   snapshots must be available and no more than 24 hours old.
5. Create release-specific manual RDS snapshots for both databases and wait
   until both are `available`. Record their identifiers in the release ticket.
6. Confirm `backend-secrets` and `topup-secrets` ExternalSecrets are Ready.
7. Confirm `REAB_INTERNAL_API_KEY` exists in both production application
   secrets without printing its value.
8. Record live deployment image references and replica health in the release
   ticket.
9. Smoke-test the production Automations workspace and confirm the backend
   logs contain no `No connections available`, `POOL_CONNLIMIT`, or
   `POOL_ENQUEUELIMIT` errors since the latest backend rollout.
10. Confirm TopUp has `maxUnavailable: 0`, its TCP readiness probe targets port
    3000, and the current replica count remains available during replacement.

The check script is read-only. It never creates a snapshot, changes a secret,
or applies a manifest.

## Shared internal API key cutover

`REAB_INTERNAL_API_KEY` must be the same non-empty, production-only value in
both `production/reab-backend` and `production/reab-topup` in AWS Secrets
Manager. Do not reuse the staging key, store the value in this repository, put
it in a release ticket, or print it in logs.

Before changing either secret, record both current Secrets Manager version IDs
in the restricted release record. Generate one cryptographically random key,
merge it into both existing JSON objects without replacing their other fields,
and create a new secret version for each object. Treat this as a coordinated
change: if either write fails, move both secrets' `AWSCURRENT` stage back to
their recorded prior version IDs.

The ExternalSecrets refresh and Reloader annotations can restart both
applications. Perform the cutover in the approved maintenance window, wait for
both ExternalSecrets to become Ready, wait for both deployments to complete,
then run `scripts/check-communications-release.sh --live`. The script verifies
presence without displaying the key. Keep automation delivery and signal scans
disabled throughout this operation.

## Migration review

Backend migrations run in the deployment init container from inside the VPC.
The rolling strategy uses `maxUnavailable: 0`; a failed migration prevents the
new pod becoming ready while existing pods continue serving traffic.

Before approving the backend release:

- review the generated SQL or migration source;
- confirm lifecycle seed migrations are idempotent;
- confirm the final lifecycle-delay migration restores 24-hour waits;
- confirm all new schema fields are additive or nullable;
- capture the backend manual RDS snapshot identifier.

TopUp's production database is private and cannot be migrated from a
GitHub-hosted runner. The release image therefore runs the guarded migration
script from the replacement pod, inside the VPC, before Nest starts. The
production deployment also uses `maxUnavailable: 0`, so a failed migration
leaves the current pod serving and blocks the replacement from becoming ready.

Before approving the TopUp release:

- run Prisma validation and the migration tests in CI;
- confirm the release image contains the Prisma CLI, `prisma/`,
  `prisma.config.ts`, and `scripts/deploy-prisma-migrations.mjs`;
- confirm the workflow no longer fetches a production database URL or attempts
  to connect to production RDS from a GitHub-hosted runner;
- confirm the communication attribution migration is additive;
- capture the TopUp manual RDS snapshot identifier;
- do not run `prisma migrate reset` or `db push` in production.

## Rollout order

1. Merge the infrastructure safety PR. Verify the rendered production values,
   but keep all application image tags unchanged.
2. Merge and deploy the scoped backend PR. Verify migrations, `/health`, pod
   readiness, and that delivery remains disabled.
3. Observe shadow-mode event ingestion, enrollment creation, suppression, and
   error rates. There must be no lifecycle email deliveries.
4. Merge and deploy the scoped admin and web PRs. Smoke-test automation pages,
   tracked links, logged-out return handling, and Oxam support opening.
5. Merge the TopUp migration-runner PR through `staging`, then include it in the
   reviewed TopUp production release. Verify the replacement pod completes its
   guarded migration before starting. Then verify event publishing,
   recovery-link generation, cleanup scheduling, ledger search, and no
   regression in payment completion.
6. Keep delivery disabled until shadow-mode acceptance is signed off.

## Shadow-mode acceptance

Verify all of the following before creating an activation PR:

- events are ingested once and idempotency keys suppress duplicates;
- the expected automation enrollments are created;
- scheduled dates use production delays;
- unsubscribe, consent, frequency cap, and suppression rules are honored;
- template rendering and HTTPS image URLs are valid;
- TopUp recovery and support URLs point to production domains;
- TopUp outcomes are attributed after the tracked action;
- no email is sent while `AUTOMATION_DELIVERY_ENABLED=false`;
- application and migration error rates remain at baseline.

## Activation is a separate PR

The first activation PR must use a real internal canary allowlist and a small
set of campaigns. It may set delivery to true only after the allowlist is
verified. Keep signal scans off during the first canary unless the release
owner explicitly approves them.

After canary emails and links pass, widen the allowlist in reviewed steps. A
later PR may remove the allowlist only after campaign metrics, complaints,
unsubscribes, bounces, and TopUp outcomes have been reviewed.

## Rollback and kill switches

Application rollback:

1. Set `AUTOMATION_DELIVERY_ENABLED=false` and
   `AUTOMATION_SIGNAL_SCANS_ENABLED=false` if either was enabled.
2. Revert the production image tag to the recorded pre-release tag through an
   infrastructure PR.
3. Wait for rollout completion and verify health, logs, and the affected user
   path.

Database rollback:

- Prefer a forward-fix for additive migrations.
- Do not restore an RDS snapshot while healthy production writers are active.
- Snapshot restoration requires an incident owner, a maintenance decision,
  confirmed recovery point/objective, and a documented connection cutover.
- Keep delivery disabled throughout any database recovery.

The immediate communications kill switch is
`AUTOMATION_DELIVERY_ENABLED=false`. The immediate scan kill switch is
`AUTOMATION_SIGNAL_SCANS_ENABLED=false`.

## Post-release evidence

Attach the following to the release ticket:

- scoped PR URLs and merge SHAs;
- production image references before and after;
- manual snapshot identifiers and timestamps;
- migration job/init-container logs;
- ExternalSecret Ready output with values redacted;
- health and rollout status;
- shadow-mode enrollment and suppression counts;
- canary delivery, click, action, complaint, unsubscribe, and bounce results.
