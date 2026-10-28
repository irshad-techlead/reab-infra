# Phase 3 staging email alerts

The owner requested email-only operational alerts to `irshad.ansari@ulearna.com`
on 27 October 2026 and asked to remove PagerDuty. The intended replacement is
Alertmanager → a dedicated Phase 3 AWS SNS topic → that email address. The
existing dashboard alert route provides an infrastructure pattern, but its topic,
subscription and IAM scope belong to a different service and must not be reused
without review. Email must work independently of the Reab application.

## Current implementation and retirement history

Infrastructure #77 retired the dedicated PagerDuty service, receiver, credential
sync and Kubernetes Secret on 27 October. Its cloud secret has a 30-day deletion
window. Seven live route checks passed, and the four rules were absent. Shared
PagerDuty account settings and unrelated alert routes were preserved. Historical
proof remains in the parent workspace's Phase 3 alert delivery evidence folder.

The replacement Terraform stack is `terraform/phase3-email-alerts`. Its default
is off. Enabling it creates exactly four managed resources: the dedicated SNS
topic, topic policy, one email subscription and one separately named inline policy
on the existing `dashboard-staging-alertmanager` role. The topic uses the existing
AWS-managed SNS key. The policy permits only publishing to the owned topic and
key use through regional SNS with this topic's encryption context. There is no
new role, access key, secret, customer KMS key or role trust change. Keep the
existing dashboard policy and service-account annotation intact.

Remote state uses the existing encrypted infrastructure state bucket with the
separate key `phase3-email-alerts/staging/terraform.tfstate` and S3 locking.
Inspect a saved plan before applying; only the four expected creates are allowed.
A later rollback must be reviewed separately and must never delete shared roles,
keys, state storage or other topics.

## Deployment and email acceptance

1. Pass Terraform validation, four mocked plan tests, alert timing/routing tests,
   localhost SNS notifier checks, renders and staging server-side dry run.
2. Review/apply the exact dedicated cloud plan. Confirm encryption, the topic
   policy and separate inline role policy by metadata; print no credentials.
3. AWS sends its normal confirmation email to `irshad.ansari@ulearna.com`.
   The recipient must confirm the subscription. No additional recipient is used.
   Reconcile pending state before retrying; do not create duplicate subscriptions.
4. Merge the checked receiver-only Flux change. Check generated routing and
   Alertmanager readiness/reload. The isolation guard must remain the next route.
   During delivery acceptance, link only `receiver`; keep the rules unlinked.
5. After subscription confirmation, run at most two synthetic incident groups,
   one warning and one critical, through Alertmanager. Include duplicates and
   matched recoveries: at most four intended firing/recovery emails. Require
   actual inbox receipt, not merely SNS or notifier acceptance. No application
   outage is included. Phone enrollment and PagerDuty acknowledgement are not
   prerequisites for this email-only path.
6. Link the four rules in a subsequent checked change only after delivery passes.
   Verify rule selection, metrics, alert state and no unexpected notifier errors.
   Preserve grouping (30s wait, 5m updates, 3h unresolved repeat) and recovery.

The two-group live delivery drill passed on 27 October 2026. The authorized
recipient's Hostinger inbox contained exactly two firing messages at 13:52 Dubai
and their two matched recoveries at 13:57. Each rendered body contained only the
reviewed operational fields and SNS's standard footer. Resubmitting the same two
alert instances produced no extra email. The owned topic's CloudWatch publish
count was four: two in each of those minutes. No synthetic alert remained active.
Shared Alertmanager SNS counters also include dashboard traffic, so they must not
be interpreted as counts for this topic. Evidence and the inbox screenshot are
in the parent workspace's `deliverables/phase3-email-alerts-2026-10-27` folder.

The root links `phase3-staging-alert-rules` separately, with a dependency on
`phase3-staging-alert-receiver`. The initial activation applied four rules. The
optional-evidence update adds the fifth rule described below and its exact name
to the existing receiver allowlist. After that reviewed rollout, confirm five
healthy selected rules and Flux readiness. IAM, recipients, grouping, production
routes and AI flags are unchanged. The local rules-only bundle remains useful
for rendering; normal deployment uses the checked root links.

SNS usage charges apply; its published standard rates are US$0.50/million
requests and US$2/100,000 email deliveries before allowances, KMS, transfer and
tax. Reusing the existing AWS-managed key adds no new customer-key subscription.
This channel is independent of Reab's API. Named response ownership, backup
coverage, delivery-failure handling and an external monitoring heartbeat remain
separate operational acceptance items. Do not infer mailbox delivery from a
successful publish, nor whole-cluster outage detection from in-cluster checks.

## Prepared alert conditions

### BytePlus durable worker monitoring

The 28 October change prepares three additional staging alerts and the existing
worker's read-only backend status collector. Deploy the backend execution-status
endpoint and additive runtime tables first, then the moderation image, then this
configuration. No capture, tagging, transcription or BytePlus execution flag is
enabled by this rollout. The collector uses the existing service credential,
allows only the staging backend host, caches reads for 30 seconds, and exports
fixed aggregate labels. Failed/unknown status is never rendered as an empty queue.

The primary responder is **Irshad at irshad.ansari@ulearna.com**, confirmed on
28 October 2026. There is **no backup yet**; do not claim redundant response
coverage or unattended operating acceptance. Email recipients and the SNS topic
remain unchanged. No PagerDuty, phone push, new IAM access or cloud resource is
included. A further live delivery drill needs its own exact notification scope.

| BytePlus alert | Condition | Delay | Severity |
| --- | --- | --- | --- |
| Ledger unavailable | Authenticated ledger metrics fail or disappear | 5 minutes | Critical |
| Execution needs review | Unresolved paid outcome, frozen-policy mismatch, active review/hold, or pending work over 120 seconds | 1 minute | Warning |
| Execution overdue | Durable pending work is older than 300 seconds | A further 1 minute | Critical |

These are qualification thresholds, not measured production guarantees. Healthy
status is required to interpret queue counts. An availability failure supersedes
apparent recovery caused by missing data. Historical completed/review records
remain in SQL; closed-trial review records alone do not repeatedly page. An
unresolved paid submission remains visible even after its trial expires.

For an uncertain submission, stop new spending, keep its reservation, and inspect
the existing provider task inventory read-only. If the exact task ID is found,
use the authenticated reconciliation operation only within the fixed approved
read window. It must verify the provider-echoed original client token, Vid and
space. It never submits another task. Do not guess a task ID, reset a budget,
extend a frozen trial, approve content or change a provider template. If a task
cannot be identified, or the read window has closed, preserve the unresolved
record and obtain a separately scoped accounting recovery decision.

The read window can extend up to 24 hours beyond the fixed submission expiry,
only if that exact window and read budget were approved in the immutable policy.
Disabling execution stops both submission and provider reads. A returned task ID
is still saved for accounting if disablement occurs during its submission.

If private evidence storage is unavailable, keep the result pending/review without
effective-label changes. A flag change while storage is awaited rolls back the
SQL receipt; a possible orphan object follows the existing private lifecycle.
Compare durable counts before/after a restart, verify no duplicate task/budget
consumption, and require a matching recovery email after the underlying condition
clears. Local rule/notifier tests do not prove a live inbox delivery.

| Alert | Condition | Delay | Severity |
| --- | --- | --- | --- |
| Moderation target unavailable | All staging scrapes fail, or the selected target disappears | 5 minutes | Critical |
| Moderation deployment unavailable | Desired replicas are positive but no replica is available | 5 minutes | Critical |
| Analysis execution failed | Top-level publication/classification job failure in the last 10 minutes | 1 minute | Warning |
| Analysis job overdue | Publication age exceeds 220 seconds, or classification age exceeds 55 seconds | A further 1 minute | Critical |
| Optional evidence failed | Transcription or evidence-export execution failure in the last 10 minutes, even when safety succeeds | 1 minute | Warning |

These are initial thresholds tied to worker request caps, not measured latency
SLOs. A scrape failure can indicate monitoring or network failure. Child-stage
failures are not counted again, and normal safety rejections are not job failures.
The optional-evidence warning covers the `shadow_transcription` and
`evidence_export` child stages only in the staging publication pipeline. A
normal safety policy rejection or an unrelated child-stage failure does not
trigger it. Repeated failures in the same pipeline share one alert group. The
original failed-job rule continues to count top-level failures independently.
The optional rule also detects a first nonzero counter series with no sample
ten minutes earlier. Otherwise its first failure could be missed when the first
scrape sees one rather than zero. The fallback clears after the same lookback;
an ordinary reset to zero does not trigger it.

For this warning, inspect read-only `/internal/content-transcription/status`
and `/internal/content-classification/status` using the existing internal
service credentials. Never paste the token, provider responses, URLs or receipt
contents into email. A reserved/storing window can mean an uncertain paid
outcome: preserve it and reconcile the stored receipt before considering any
separately authorized recovery. Do not reset a trial, refund a reservation,
replay provider work, change a safety decision or enable capture to silence an
alert. Restore normal readiness first; verify that the lookback clears and the
matching recovery email arrives.

This warning observes failures seen by a running worker. It does not detect a
process crash before a counter is scraped, a queued job which never starts, a
failed scrape/notification pipeline, or every expired/uncertain ledger state.
Durable queue/ledger monitoring, full cost, capacity and recovery remain separate
Phase 3 acceptance work. Capture/tagging/audio/transcription flags stay unchanged.

## Payload and routing requirements

The email route must preserve exact staging/service/alert/pipeline/severity
filters and bounded payloads. Include only operational metadata, state and
counts. Do not include arbitrary annotations, titles, transcripts, identities,
exceptions, media URLs or grants. Review actual notifier output before rollout.
Group by alert name, namespace, pipeline and severity; the prior approved defaults
were a 30-second grouping wait, five-minute update interval and three-hour repeat
interval. Enable recovery messages. Provider acceptance is not inbox receipt.

## Validation and rollback

Run with Python 3.11+, PyYAML 6.0.3, Prometheus 3.7.2 and Alertmanager 0.28.1:

```sh
python scripts/phase3-alerting/download-tools.py /tmp/reab-alert-tools
python scripts/phase3-alerting/check-alerts.py --tools /tmp/reab-alert-tools
kubectl kustomize manifests/phase3-alerting/staging
kubectl kustomize manifests/core/monitoring/prometheus
```

Checks cover 15 rule timing/recovery cases and 130 receiver-present/absent,
all-alert, namespace and allowlist cases. A real local Alertmanager signs SNS
requests with dummy credentials and verifies sanitized firing/recovery subjects,
message bodies, duplicate suppression, invalid-alert suppression and unchanged
legacy routing. Every local notifier points only at localhost. No cloud apply
or external notification occurs in CI. Kubernetes server-side dry run is an
additional schema check; live route and inbox checks remain required.

To stop these alerts, remove the owned rules link first and verify the owned rules
are absent. Keep the receiver and isolation guard until their producer is gone.
A receiver rollback must preserve the guard and unrelated routes; do not restore
the retired PagerDuty credential or integration. Remove the four owned SNS stack
resources only through a separately reviewed Terraform destroy plan. No BytePlus,
AI, production or shared PagerDuty account change is included.

## Official references

- [Alertmanager SNS configuration](https://prometheus.io/docs/alerting/latest/configuration/#sns_config)
- [SNS email confirmation](https://docs.aws.amazon.com/sns/latest/dg/sns-email-notifications.html)
- [SNS encryption permissions](https://docs.aws.amazon.com/sns/latest/dg/sns-key-management.html)
- [SNS prices](https://aws.amazon.com/sns/faqs/)
