# Recover stalled managed video reviews

Pin the guarded moderator candidate 00fb8f881b35ac68b71f77877a854b260f39a1d0, built by passing workflow 40684047452, at immutable digest sha256:b7e74d67b875bd006cf33c92b23d3760fbfcac8b0e37dbc7f9362099e10b8a12. This extends the existing production HLS/download fix, without promoting unrelated staging changes.

VIDEO_REVIEW_LOCK_ENABLED enables a per-video database claim and internal activity endpoint. The claim survives cancelled HTTP waits until actual executor work ends; it uses a dedicated connection rather than reserving the analysis/readiness pool. Nine guard/activity/authentication tests and the existing moderation suites pass. An isolated production-database smoke test confirmed idle detection, exclusive claims, normal release and connection-exit release without writing a record or calling an AI provider.

BATCH_VIDEO_MODERATION_RECOVERY_ENABLED prepares activation for the separately reviewed backend recovery release. The currently deployed main-a85464b backend does not implement this flag. Do not merge/deploy the recovery backend until this infrastructure rollout completes, the previous unguarded moderator is retired, and authenticated activity/readiness checks pass. The backend migration adds durable attempt/timing/failure metadata before its worker starts.

Recovery scans every minute, admits one automatic review at a time and retries only recognized technical failures after 5/15/60-minute delays, at most three times. Existing BytePlus assets, due times, privacy and per-platform settings remain intact. Actual rejected/human-review outcomes, future schedules and inactive owners are excluded. No score or approval backfill is performed.

Disable BATCH_VIDEO_MODERATION_RECOVERY_ENABLED to pause admission. Keep the additive backend schema and retry history. Let in-flight guarded reviews finish or reconcile before restoring a previous moderator digest. Models, prompts, thresholds, authentication, resources and the existing legacy moderation endpoint configuration are otherwise unchanged.
