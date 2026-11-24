# BytePlus production moderation canary

The dedicated worker starts with zero replicas. The production Backend takes the canary route only when the video's post ID, owner ID, and review revision match the shared allowlist. The isolated worker checks those fields again before accepting the review. The current moderation worker continues to receive other production traffic.

## Prepare the run

- Confirm the scoped Backend release is running on every replica, the current moderation worker is healthy, and the dedicated worker image matches the approved build.
- Verify the dedicated endpoint has 5 RPM, 60,000 TPM, and enough remaining tokens under its 150,000-token cap. The endpoint is `ep-20261124115435-fwks9`. The AWS secret is `production/reab-byteplus-moderation-canary`. If its temporary endpoint-scoped key is due to expire before the canary ends, rotate only that key and verify External Secrets has refreshed it. The dedicated worker receives only the ModelArk endpoint and inference key from this secret.
- Use two or five new private synthetic drafts owned by the QA operator, as specified for the test. Confirm their actual post IDs, owner IDs, intended review revisions, media checksums, and privacy before dispatch. For the two-video follow-up use the attributed news and benign controls. The earlier five-video set includes two benign posts, attributed news, a direct threat, and a gambling promotion. Use the active policy revision to record the expected outcome for each case. Use silent fixtures unless there is a separate approved production speech credential. These fixtures do not measure speech recognition.
- Set the `plan` key on the `byteplus-video-moderation-canary` ConfigMap in `production`. Its JSON must contain epoch-millisecond `not_before` and `expires_at` and exactly two or five `posts` with `byte_id`, `owner_id`, and `revision` for each. The window cannot exceed one hour.

## Public upload pilot

- Verify Seed Speech Streaming 2.0 is active. Store its dedicated production key in AWS Secrets Manager in `eu-west-1` under `production/reab-byteplus-moderation-speech` in the JSON field `SEED_SPEECH_API_KEY`. Verify a spoken synthetic fixture produces a transcript and a saved audio-stage result before routing public uploads.
- Add `"mode":"public"` to the plan for exactly two public videos. Select pending, encoded posts at most 60 seconds long with normal review attempts remaining. Check that neither post has an active review. Let the normal publication claim and recovery path process the selected revisions.
- Record the saved receipt and all required stages for each post, including audio when present. Calculate results for the two posts before expanding. OpenAI is the fallback for an incomplete BytePlus review. If both fail, the post remains unpublished without a completed decision. Keep the pilot capped until both posts have verified outcomes.

## Run and collect results

- Run one dedicated replica with the plan and confirm readiness. Load the same plan into the Backend through its ConfigMap reference and wait for healthy rollout and verification on every replica. Confirm the dedicated service still accepts only requests from the production Backend.
- Submit the private drafts through ordinary publication, sequentially. Before starting the next, confirm the previous decision and exact job, attempt, and revision in the saved receipt. Record whether BytePlus or the OpenAI fallback completed it, its decision, required stage coverage, duration, and any rate error. One process spaces inference starts at least 13 seconds apart. The endpoint separately enforces 5 RPM.
- Compare canary receipts with a read-only sample of ordinary jobs in the same window. Verify the private controls stayed outside public feeds and no other post reached the dedicated worker. Stop new test submissions if the route, provider quota, or privacy check fails.
- After all started jobs settle, withdraw the plan, reload the Backend, and return the dedicated worker to zero replicas. Verify ordinary moderation still reaches the existing worker.
