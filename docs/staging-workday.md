# Staging workday

## Temporary continuous development mode

The staging CronJob currently sets `STAGING_ALWAYS_ON=true` and reconciles every five minutes including weekends. The website and API keep the normal public window. Outside it the existing team IP allowlist and callback exceptions still apply. The dedicated search ASG has ScheduledActions suspended and minimum, desired and maximum set to one. Its weekday startup and stop rules remain in AWS. Avoid temporary search overrides during continuous mode.

To return to the workday, remove STAGING_ALWAYS_ON from the staging CronJob in Git, keep the zero-replica fix and clear any unexpired awake-until annotation. Check KEDA, the next reconciliation and the application drain before verifying store shutdown. Resume only ScheduledActions for the group named in scripts/wake-staging.py after checking its identity and both recurring actions. Set the search group to the correct current capacity when resuming, since past triggers do not replay. Use one on weekdays from 07:45 until 20:00 Dubai time and zero otherwise. Check the next scheduled transition.

## Normal schedule

The staging-workday CronJob checks Dubai time every five minutes. On weekdays it requests startup at 07:30. It starts six dependencies first, then allows one minute for cold starts before restoring applications. The staging website and API keep the separate 08:00–20:00 public gate. At 20:00 the job stops 17 apps, then scales down the six dependencies on a later check after the apps drain. Weekends remain off. The separate search ASG starts at 07:45 and stops at 20:00.

After-hours staging webhooks including test payments, uploads and messages may be lost. Deployments and tests requiring running staging services should run during the workday or during an override. Chat QA fixtures and caches may be refreshed after startup. Stateful claims are retained. The stateful targets are the three QA PostgreSQL instances, Gorse Redis and Qdrant. Staging ProxySQL is the sixth dependency. Leave the separate main redis-staging instance running until the failed Helm release and mutable Redis image are resolved. Staging-hours authorization stays available. The reserved RDS instance, shared top-up database, EKS limits and production workloads are outside the schedule.

## Team access

Run from this repository with the existing Reab Kubernetes context. The override is an expiry timestamp, not a change to the allowlist. Wait up to five minutes for reconciliation plus startup time.

- Wake for two hours with `python3 scripts/wake-staging.py 120`.
- Include off-hours search with `python3 scripts/wake-staging.py 120 --search`. This requires the reab AWS profile. It sets a one-time stop before requesting the staging search worker. Verify the group name in the script after a node group replacement. The override must finish before the next morning startup.
- End the app override with `python3 scripts/wake-staging.py 0`. An existing search deadline still applies independently.
- Use `--dry-run` to validate permissions for the app override without setting it.

## Verification and recovery

Check `kubectl -n staging get cronjob staging-workday`, recent job logs, deployment readiness, staging backend-scaledobject pause status and the stateful pods in staging, qdrant-staging and gorse-redis-staging. Check proxysql in proxysql-staging. Only the scheduler's own KEDA pause is removed. After a restore verify the search index and staging login before starting QA. Production admission and node capacity limits must remain independent.

To suspend scheduling, first wake apps, verify deployment counts and KEDA recovery, then set spec.suspend to true in the CronJob through GitOps while the override is active. Do not remove the job while services are asleep. Search remains independently scheduled. For a non-mutating shutdown rehearsal set PREFLIGHT=1 on a one-off copy of the job. Run local tests with `python3 -B scripts/test-staging-workday.py`.
