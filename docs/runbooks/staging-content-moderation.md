# Staging content moderation

Staging video review runs in the `staging/content-moderation` deployment. It
uses the existing content moderation pipeline, staging database credentials,
and `http://backend.staging.svc.cluster.local` for completion callbacks.
There is no public ingress. Production/DigitalOcean configuration is unchanged.

The single-replica deployment uses `maxSurge: 1` and `maxUnavailable: 0` so a
replacement can pass readiness before the old pod stops serving. Rollouts need
temporary capacity for a second moderation pod (500m CPU and 2 GiB memory). If
that capacity is unavailable, the existing pod remains available and the
rollout waits; add staging capacity or schedule a maintenance window rather
than reducing `maxUnavailable` protection.

The backend configuration in AWS Secrets Manager `staging/reab-backend` must set
`MODERATION_BASE_URL=http://content-moderation.staging.svc.cluster.local:8000/api/`
and `VIDEO_MODERATION_TIMEOUT_MS=180000`. Change the backend URL only after
the new deployment is Ready and `/health/ready` reports its database and ASR
dependencies ready. The generic backend HTTP timeout remains unchanged.

The moderator reads only required fields from `backend-secrets`. The checked-in
legacy `.env-stage` file must not be used: its database and callback are obsolete.
The existing staging models (`tiny`, `gpt-4o-mini`, `gpt-4o`) and decision
thresholds (0.4 flag / 0.5 reject) are retained. The production pending-video
sweep is disabled in staging.

The `content_moderation` repository's staging branch builds CPU images into
`reab-moderation` and updates only this environment's image tag. For rollback,
restore the previous known-good staging image and corresponding backend URL;
do not route staging jobs to a production-configured moderator.

Validate a release with real moderation scores/callbacks, then the normal batch
worker's Reab and connected-platform state transitions. Never set approval or
publication state manually to complete an acceptance test.
