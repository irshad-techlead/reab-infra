# Phase 3 staging alerts

The prepared route sends staging moderation incidents to PagerDuty Events API v2.
The intended recipient is `admin@reab.com`, with phone push for critical incidents
after a responder signs in to the mobile app. An email-only low-urgency rule is
intended for warnings. Verify these settings in the actual Free Incident
Management account; do not rely on features temporarily available in a trial.

The initial setup uses PagerDuty's email and mobile delivery. It needs no new SNS
topic, email service or Reab application dependency. A separate SNS email path
remains an option for a later, separately reviewed infrastructure change.

## Current state

- The receiver and four rules are an opt-in Kustomize directory at
  `manifests/phase3-alerting/staging`. No Flux root references it.
- A narrow shared-config guard reserves only `namespace=staging` and
  `alert_scope=reab-phase3-staging`. It discards this scope when the dedicated
  receiver is unavailable instead of sending it to the production Slack route.
- Other namespaces and existing alert scopes keep their existing routing.
- Account signup, the Free subscription, the named responder, mobile enrollment,
  secure key storage and actual notification receipt must be verified before
  this setup can be marked active. The signup encountered a CAPTCHA failure.
- This work changes no upload, tagging/capture flag, AI budget or BytePlus setting.

## Alert conditions

| Alert | Condition | Delay | Intended urgency |
| --- | --- | --- | --- |
| Moderation target unavailable | All staging scrapes fail, or the selected target disappears | 5 minutes | Critical |
| Moderation deployment unavailable | Desired replicas are positive but no replica is available | 5 minutes | Critical |
| Analysis execution failed | A top-level publication/classification job failure is observed in the last 10 minutes | 1 minute | Warning |
| Analysis job overdue | Actual publication job age exceeds 220 seconds, or classification age exceeds 55 seconds | A further 1 minute | Critical |

These are initial operational thresholds tied to the deployed worker's request
caps, not measured latency SLOs. A scrape failure can indicate a monitoring or
network problem rather than an application outage. Child-stage failures are not
counted again as job failures. A normal safety rejection is not an execution
failure. Full queue-age, uncertain-outcome, cost and representative capacity
acceptance remain separate Phase 3 work.

Incidents group by alert name, namespace, pipeline and severity. The initial
grouping wait is 30 seconds, updates group for five minutes, and the Alertmanager
repeat interval is three hours. Configure and verify acknowledgement and bounded
escalation in PagerDuty; the repeat interval alone is not a limit on total repeats.
Recovery events are enabled. Provider acceptance is not inbox/device receipt.

## Safe payload

The service URL, source and component are fixed. The route permits only the four
reviewed alert names, the staging scope, the moderation service, the two known
pipelines (plus `none` for availability) and warning/critical severities. Exported
details are limited to those fields, state and alert counts. No arbitrary label,
annotation, transcript, title, user identity, exception, media URL or signed grant
is included. The runbook link is the private GitHub source of this document.

Alertmanager 0.28.1 fills omitted PagerDuty detail defaults automatically. The
receiver explicitly replaces `firing`, `resolved`, `num_firing`, and
`num_resolved` with counts; omitting them can expose full alert JSON even when
other custom details are present. The local notifier test checks the actual wire
payload with synthetic private markers and a localhost-only destination.

## Account and activation sequence

1. The human account owner completes the official `type=free` signup, password,
   verification, CAPTCHA and terms. Confirm the chosen service region. Do not
   activate a paid plan. Confirm the ongoing Free subscription, not merely a
   time-limited trial, before acceptance.
2. Confirm a named responder and verified email contact for `admin@reab.com`.
   Enroll their phone in the PagerDuty app. Set critical rules to email and push;
   set low urgency to email. Do not add SMS/phone contacts as part of this scope.
3. Prepare the exact service/integration and secret-storage review. Creating a
   service-scoped Events API v2 key and storing it are security-sensitive actions
   requiring confirmation. No account API key or broad administration token is
   needed. Keep keys out of Git, chat, screenshots, shell history and logs.
4. Store the reviewed key in the approved secret source and synchronize the
   Kubernetes Secret `staging/reab-phase3-staging-pagerduty`, field `routing-key`.
   Confirm recovery/ownership of that secret source. No cloud secret, IAM grant
   or Kubernetes credential is provisioned by these manifests or offline tests.
5. Deploy the shared isolation guard first and confirm Alertmanager is healthy.
   The generated receiver must exist before applying the rules. Confirm the
   Operator selects the staging AlertmanagerConfig and can resolve its Secret.
6. Explicitly apply/link the opt-in receiver/rules only after the above checks.
   Inspect the generated route with `amtool config routes show/test` without
   printing the full configuration or any key. The Operator enforces the staging
   namespace and sets its first-level route to continue. The next guard must
   stop it before existing production Slack routes. If the receiver is rejected,
   the guard intentionally drops this new scope; activation is not successful.
7. Run the reviewed firing/recovery drill only after the recipient, phone and
   test-message scope are confirmed. Record email arrival, phone arrival,
   acknowledgement, deduplication, reminders, resolution and failure behavior.
   Repeat while Reab's application API is unavailable within an approved outage
   scope. Do not infer this independence test from a mocked local pass.

No direct cloud apply, live notification or secret creation occurs in the CI job.
Do not disable an existing channel or change production to get a staging test to
pass. If user signup still fails after a manual attempt in a fresh browser, the
account owner should use PagerDuty support; submitting a support message is a
separate action.

## Failure handling and rollback

- Missing/rejected Secret or receiver: keep the rules inactive, inspect the
  Operator event reason and confirm the staging isolation guard is still present.
- Delivery failures: inspect bounded notifier error counters and retry status;
  do not log request payloads, provider responses containing keys, or full config.
- Overdue native work: inspect the actual worker and stage; do not free an
  occupied slot, reset a spent budget or requeue an ambiguous paid request.
- Maintenance: create a scoped, expiring silence for the exact staging scope only
  after its review. It must not suppress production or unrelated staging alerts.
- Deactivation: first silence/remove the owned rules and resolve test incidents,
  then remove its receiver and retire the paired key/source after confirmation.
  Retain the isolation guard until no owned rules can emit alerts. Removing the
  guard first can leak owned alerts into production Slack.

An independent external monitoring heartbeat and delivery-failure escalation
remain acceptance items. A monitor inside this cluster cannot prove detection
of the whole cluster's disappearance. No new external monitoring subscription
is included in this change.

## Local checks

Use Python 3.11+ with PyYAML 6.0.3. The tools match staging: Prometheus 3.7.2 and
Alertmanager 0.28.1. Downloads verify official release checksums before extracting
the specific executable members.

```sh
python scripts/phase3-alerting/download-tools.py /tmp/reab-alert-tools
python scripts/phase3-alerting/check-alerts.py --tools /tmp/reab-alert-tools
kubectl kustomize manifests/phase3-alerting/staging > /tmp/reab-stage-alerts.yaml
kubectl kustomize manifests/core/monitoring/prometheus > /tmp/reab-monitoring.yaml
```

The rule tests cover missing targets, real five-minute thresholds, replica
recovery, both worker deadlines, counter resets, child-stage duplication and
production exclusion. The routing tests cover absent/present receiver, the
Operator's continue behavior, invalid labels and unchanged legacy routing. A
real local Alertmanager verifies trigger, duplicate and resolve payloads without
contacting PagerDuty, Slack, email or a phone. Server-side Kubernetes dry run is
an additional schema check when cluster access is available.

## References

- [PagerDuty plans](https://www.pagerduty.com/pricing/)
- [Prometheus integration](https://www.pagerduty.com/docs/guides/prometheus-integration-guide/)
- [Alertmanager configuration](https://prometheus.io/docs/alerting/latest/configuration/)
- [Default detail handling in deployed Alertmanager](https://github.com/prometheus/alertmanager/blob/v0.28.1/config/notifiers.go)
- [Cloudflare challenge troubleshooting](https://developers.cloudflare.com/cloudflare-challenges/troubleshooting/challenge-solve-issues/)
