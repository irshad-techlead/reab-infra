# BytePlus production moderation canary

The dedicated worker can run in short-video or signed canary mode. A signed canary review is bound to the video's post ID, owner ID, and review revision. The isolated worker verifies this scope before accepting the review. The regular moderation worker continues to receive other production traffic.

## Default review for new public short videos

- Keep the signed pilot plan empty. Supply the ongoing key for the verified production ModelArk endpoint through the short-video secret and confirm the Seed Speech secret is ready.
- Renew the endpoint-scoped key before its `EXPIRES_AT` value in AWS Secrets Manager. Confirm External Secrets has synced the replacement and the worker has loaded it.
- Deploy the compatible Backend and pin the dedicated worker to the tested short-video image. Start one ready worker process and verify both the configured endpoint and its capacity before setting a cutover.
- Set `short_video_not_before` in the Backend's routing ConfigMap to the planned UTC cutover time. The route selects encoded public uploads up to 45 seconds that were added after cutover.
- Confirm a new upload saves a complete BytePlus receipt. When capacity is busy, the same review revision must return to BytePlus. An OpenAI receipt must record a confirmed BytePlus failure reason.
- For rollback, remove the cutover and wait for Backend replicas to load the change before scaling down the dedicated worker.

## Prepare the run

- Confirm the scoped Backend release is running on every replica, the current moderation worker is healthy, and the dedicated worker image matches the approved build.
- Verify the dedicated endpoint has 5 RPM, 60,000 TPM, a finite usage cap, and enough remaining tokens for the cohort. The endpoint is `ep-20261124115435-fwks9`. The AWS secret is `production/reab-byteplus-moderation-canary`. If its temporary endpoint-scoped key is due to expire before the canary ends, rotate only that key and verify External Secrets has refreshed it. The dedicated worker receives only the ModelArk endpoint and inference key from this secret.
- Use two or five new private synthetic drafts owned by the QA operator, as specified for the test. Confirm their actual post IDs, owner IDs, intended review revisions, media checksums, and privacy before dispatch. For the two-video follow-up use the attributed news and benign controls. The earlier five-video set includes two benign posts, attributed news, a direct threat, and a gambling promotion. Use the active policy revision to record the expected outcome for each case. Use silent fixtures unless there is a separate approved production speech credential. These fixtures do not measure speech recognition.
- Set the `plan` key on the `byteplus-video-moderation-canary` ConfigMap in `production`. Its JSON must contain epoch-millisecond `not_before` and `expires_at` and exactly two or five `posts` with `byte_id`, `owner_id`, and `revision` for each. The window cannot exceed one hour.

## Public upload pilot

- Verify Seed Speech Streaming 2.0 is active. Store its dedicated production key in AWS Secrets Manager in `eu-west-1` under `production/reab-byteplus-moderation-speech` in the JSON field `SEED_SPEECH_API_KEY`. Verify a spoken synthetic fixture produces a transcript and a saved audio-stage result before routing public uploads.
- Add `"mode":"public"` to the plan for exactly two public videos. Select pending, encoded posts at most 60 seconds long with normal review attempts remaining. Check that neither post has an active review. Let the normal publication claim and recovery path process the selected revisions.
- Record the saved receipt and all required stages for each post, including audio when present. Calculate results for the two posts before expanding. OpenAI is the fallback for an incomplete BytePlus review. If both fail, the post remains unpublished without a completed decision. Keep the pilot capped until both posts have verified outcomes.

## One-time selector for new public uploads

- Verify the compatible Backend release, the `byteplus_publication_pilot_slots` migration, and the signed-grant worker image. Use a fresh 32-character lowercase hexadecimal `pilot_id` generated with `openssl rand -hex 16`. Save a plan containing only `mode` set to `public_next_two`, `pilot_id`, `not_before`, and `expires_at`. The times are epoch milliseconds, with at most one hour between them. Allow time for the runner and all Backend replicas to load the plan before `not_before`.
- Only newly uploaded, encoded public videos up to 22 seconds long can claim seats. The database reserves at most two posts for that pilot ID. Retries for the same revision use its original seat, and a later revision of that post goes through the regular worker. Check the two reservations in `byteplus_publication_pilot_slots` and record the matching review receipts when they settle.
- Remove the plan and return the worker to zero after the two reviews settle or the window closes. Verify the regular moderation route remains healthy. Keep the reserved seats for the historical record.

## Run and collect results

- Run one dedicated replica with the plan and confirm readiness. Load the same plan into the Backend through its ConfigMap reference and wait for healthy rollout and verification on every replica. Confirm the dedicated service still accepts only requests from the production Backend.
- Submit the private drafts through ordinary publication, sequentially. Before starting the next, confirm the previous decision and exact job, attempt, and revision in the saved receipt. Record whether BytePlus or the OpenAI fallback completed it, its decision, required stage coverage, duration, and any rate error. One process spaces inference starts at least 13 seconds apart. The endpoint separately enforces 5 RPM.
- Compare canary receipts with a read-only sample of ordinary jobs in the same window. Verify the private controls stayed outside public feeds and no other post reached the dedicated worker. Stop new test submissions if the route, provider quota, or privacy check fails.
- After all started jobs settle, withdraw the plan, reload the Backend, and return the dedicated worker to zero replicas. Verify ordinary moderation still reaches the existing worker.
