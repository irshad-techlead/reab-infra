# Bounded staging web pilot — 22 October 2026

Capture ran from approximately 15:44 to 16:05 UTC (19:44–20:05 Dubai). The merged deployment and end-to-end pipeline worked, but the web acceptance gate remains open. Like/follow attribution needs the accompanying web fix and a live retest; actual network-offline and hidden-tab cases remain untested live. This small pilot is not a capacity or production-readiness certification.

## Deployment and scope

- Core API: merged `c747543fde079ae0cc71a904d124a7141927e385` (backend #1190).
- Web: `65b416004076d75959cf0b603e58326eea33b3da`, existing protected staging test build with collection/report flags compiled on. The fix accompanying this record was **not** in that deployed build.
- Collector, processor, relay and report worker: `sha256:8be69f83c9821bca5a9fc282220989d6f81510f4f4033414b77f1d4b97788444`. Infrastructure #44 was merged.
- Owned creator: `hamzariaz` (83267). Owned viewer, selected and signed in normally by the owner: `reab_eng` (104392). `hamza_r` was replaced and was not used for the second-account interaction proof.
- Creator fixture: synthetic public video 26432. Both accounts were admitted to reports for the owner-isolation test. Only these two actors were admitted to collection in the final pilot configuration.

The keyboard End seek probe navigated to recommended public content instead of moving the slider. A later pointer seek worked. Consequently, some owned-actor lifecycle/retry telemetry concerns public recommended posts, not exclusively the synthetic creator fixture. No third-party account was impersonated. Do not count the keyboard probe as a successful seek test or erase either real owned account to remove test events.

## Observed results

| Case | Result and evidence |
| --- | --- |
| Merged rollout | Core and web ready, observed deployment generations matched. The new relay connected with verified TLS and processed real server outbox events. |
| Pause/resume | The media position held while paused, then advanced after resume. The SDK clock tests independently exclude paused gaps and preserve playback identity. |
| Seeking | Actual pointer seek moved the paused media position. Precise seek-jump accounting was covered locally; the pilot did not independently reconcile that specific live seek against canonical intervals. |
| Service outage, retry and reload | Collector was deliberately stopped. Six pre-reload events later reached storage after recovery: one exposure, three playback intervals and two foreground events. Delay from occurrence to delivery was approximately 108–137 seconds. This proves persisted retry across reload under collector failure, not device network-offline behavior. |
| Logout/account switch | Queued creator activity from the defined logout test interval had **zero** accepted old-account events after collector recovery. The viewer then used its own normal session. This is a bounded observation, not a proof against every asynchronous race. |
| Report owner isolation | The admitted viewer opened the creator's ready report through the normal authenticated web proxy and received **404: Report not found or expired**. Both owners were admitted, so feature gating did not cause this denial. |
| Server interactions | The viewer's real like/follow reached canonical facts as `like.created` and `follow.created`. Neither carried an originating exposure/playback context: the web integration defect described below. |
| Duplicate redelivery | A real seven-event archived batch was redelivered through the collector's existing IRSA/SQS permissions. Raw rows, distinct event identities and canonical rows were each **7 before and 7 after**. No inflated count was observed. |
| Automatic report refresh | The creator's Overview refreshed to **7 partial views and 1 identified viewer**, with an as-of timestamp of **15:53:06 UTC**. The earlier smoke baseline already contained two views; seven is a cumulative report result, not seven new views from this pilot. No report values were manually seeded. |
| Cleanup | Like and follow were restored to their original zero/unfollowed state; the staging database confirmed zero remaining test like/follow and zero unpublished outbox records. Measurement history remains legitimate pilot evidence. |

## Operational measurements

Eleven processed batches had p95 and maximum processing lag of **58,868 ms** in the aggregate sample. An early batch was near two seconds; that was not representative of the full sample. CloudWatch's sampled oldest-message maximum was nine seconds on the core queue. At 16:02:48 UTC both source queues had zero visible, in-flight and delayed messages. These are sampled observations, not continuous SLO guarantees; archive reconciliation also contributed to processing.

Between 15:48:38 and 16:02:48 UTC:

| Store | Start | End | Growth |
| --- | ---: | ---: | ---: |
| ClickHouse | 18,336 KiB | 27,268 KiB | 8,932 KiB (8.72 MiB) |
| Report MariaDB | 166,324 KiB | 166,436 KiB | 112 KiB |
| Valkey | 96 KiB | 128 KiB | 32 KiB |

Growth includes database metadata, background jobs and report activity. It is not a measured per-event storage coefficient. The final pod sample showed 1–15 millicores and approximately 3 MiB Valkey, 137 MiB ClickHouse, 104 MiB SQL, 53 MiB collector, 45 MiB processor, 56 MiB relay and 53 MiB report-worker memory. A prior ClickHouse sample reached 17 millicores. These small samples cannot size a large cohort.

The admission ledger increased by **15 accepted batches and 39,851 nanoUSD** of variable reservations ($0.000039851). The existing combined monthly forecast including reserve remained **$173** against the $200 additional monthly budget. Reservations are **not actual AWS/BytePlus charges**, exclude operator calls and depend on the model's batch/storage assumptions. Provider billing allocation remains incomplete/delayed. No new node, bucket, queue or paid Secret entry was created for this pilot.

Playback visibly remained usable with collection enabled and during collector failure. Quantitative enabled-versus-disabled responsiveness, dropped frames, browser CPU/memory and request-byte comparison were not measured. The browser's exposed DOM could not supply `getVideoPlaybackQuality()`; no FPS or dropped-frame claim is made.

## Defect and web correction

The like/follow hooks and server actions sent only the target ID. The backend already accepts optional signed `analytics_context`, so successful interactions had no evidence tying them to the displayed post.

The accompanying fix keeps at most 100 expiring origins in the admitted account's in-memory client, only while the post is visible. Likes use the displayed post ID; content follows also check the creator ID. Video actions sample and flush the current watched interval before the request so evidence ends no later than the action. Image/text origins refresh while visible. Hide/unmount, account change and client stop remove access to the origin. Ordinary profile and recommended-creator follows remain unattributed.

Server actions bound and whitelist the optional payload and use request-scoped session headers. Malformed optional input is omitted. Raw Axios errors, which may include authentication and context tokens, are not logged or propagated from these actions. The API remains responsible for signature, actor, creator, post, age and qualified-origin verification; browser-decoded claims are not an authorization boundary. The client never declares an interaction attributed.

Local validation of this correction: **68 focused tests across seven files**, including actual hook/provider lifecycle and action transport, and full web TypeScript passed. CI includes the new regressions and full TypeScript. A merged protected staging test build and fresh bounded live like/follow attribution test are still required; local tests do not make the deployed build fixed.

## Staging closure and remaining gates

At **16:16:54 UTC**, fresh verification confirmed global pause `1`, original core/analytics switches restored, collector/processor/relay/worker at zero, report-refresh and retention schedules suspended, and backup/recovery schedules active with no running jobs. Temporary HTTPRoute, ReferenceGrant and relay network exception were absent. Both application deployments were ready with Flux opt-outs removed. Web was restored to its disabled build `staging-65b416004076d75959cf0b603e58326eea33b3da-r39775432588-3`; the GitHub staging test variable remained false. Production application/database were unchanged.

The staging relay's scoped SQL identity and encrypted credential remain available for the next test; they enable no collection by themselves. The staging RDS hostname resolved to a public address outside the relay's private-CIDR NetworkPolicy. A temporary exact-address rule was used and removed. A reviewed private network/DNS path is needed for ongoing relay operation. A static public-IP exception is unsuitable for RDS failover, and the production/staging shared security group must not be broadened to solve this.

Before widening the cohort or handing collection acceptance to mobile:

1. Merge the attribution correction, build the protected staging test variant and repeat like/follow attribution with the two owned accounts. Check canonical origin IDs and the resulting creator report, then restore interactions.
2. Test an actual browser network disconnect/reconnect and a genuinely hidden/background tab. Opening a second in-app browser tab left the first document visible, so that attempt was not accepted as background coverage.
3. Reconcile the exact live seek against watched intervals; test buffering, rate changes and player replacement on the real player. Repeat affected paths in Firefox/Safari.
4. Measure browser performance against a disabled baseline, request/byte volume, diagnostics/drops and sustained freshness/storage/cost under a larger approved bounded cohort. This pilot does not demonstrate one-million-DAU throughput, multi-AZ availability or aged-data recovery.
5. Resolve the relay's private network path and retain the existing security, privacy, recovery and budget gates before persistent activation. Native lifecycle and offline tests remain the mobile team's responsibility after web acceptance.

Private operator proofs contain aggregate counts, timing and screenshots, without stored credentials or raw browser event batches. This record deliberately distinguishes live observations, local regression tests and uncompleted cases.
