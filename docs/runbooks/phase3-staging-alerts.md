# Phase 3 staging email alerts

The owner requested email-only operational alerts to `irshad.ansari@ulearna.com`
on 27 October 2026 and asked to remove PagerDuty. The intended replacement is
Alertmanager → a dedicated Phase 3 AWS SNS topic → that email address. The
existing dashboard alert route provides an infrastructure pattern, but its topic,
subscription and IAM scope belong to a different service and must not be reused
without review. Email must work independently of the Reab application.

## Retirement and current state

This change removes the dedicated PagerDuty receiver and ExternalSecret source
from Git and removes their two Flux Kustomizations from the cluster root. It
keeps all four Phase 3 rules offline. Do not apply the offline bundle directly.
The shared non-notifying guard remains for `namespace=staging` and
`alert_scope=reab-phase3-staging`, so retired or accidentally emitted alerts
cannot fall through to production Slack. Other services keep their routing.

After the checked change is merged and Flux reconciles:

1. Verify both owned Flux Kustomizations and the owned AlertmanagerConfig are
   absent. The old credentials Kustomization had `prune: false`, so its removal
   intentionally leaves its ExternalSecret for explicit cleanup.
2. Confirm the four rules are absent and no active alerts or pending delivery
   remain for the owned scope. Check Alertmanager readiness and successful reload.
3. Delete only ExternalSecret `staging/reab-phase3-staging-pagerduty`, then verify
   its owner-managed target Secret is gone. Never print its contents.
4. Schedule deletion of only AWS secret `staging/reab-phase3-pagerduty` in
   `eu-west-1`, using a 30-day recovery window. Inspect metadata only. No IAM,
   shared monitoring identity or other secret is removed.
5. Delete only PagerDuty service `Reab Phase 3 Staging` (`P6XNXUK`) and its single
   Events API v2 integration after confirming there are no unresolved incidents.
   Keep the shared Ulearna workspace, user profile, Default Service and escalation
   policy unchanged. Revoke the dedicated key by retiring its integration/service.
6. Record actual live cleanup results. A merged manifest change alone does not
   prove that the retained secret or external service was removed.

Historical evidence from 26 October remains in
`deliverables/phase3-alert-routing-2026-10-26` in the parent workspace. It records
one service integration, synchronized key and seven successful route checks.
The four rules were never activated and no synthetic incident group was sent.
Those past results do not prove email delivery or current retirement status.

## Email replacement acceptance

Prepare the exact dedicated SNS topic, email subscription, minimum SNS Publish
permission, scope, cost and rollback before making the infrastructure change.
The selected recipient is `irshad.ansari@ulearna.com`, replacing the earlier
`admin@reab.com` preference. Do not send additional tests to the old recipient.

Confirm the subscription with the recipient, then run a reviewed bounded
firing/recovery email drill. Verify actual inbox receipt, grouping, duplicate
suppression, severity and recovery messages before linking the rules. Phone
registration and PagerDuty acknowledgement are not requirements for email-only
alerts. A named responder, delivery-failure procedure and independent external
heartbeat still need operational acceptance.

## Prepared alert conditions

| Alert | Condition | Delay | Severity |
| --- | --- | --- | --- |
| Moderation target unavailable | All staging scrapes fail, or the selected target disappears | 5 minutes | Critical |
| Moderation deployment unavailable | Desired replicas are positive but no replica is available | 5 minutes | Critical |
| Analysis execution failed | Top-level publication/classification job failure in the last 10 minutes | 1 minute | Warning |
| Analysis job overdue | Publication age exceeds 220 seconds, or classification age exceeds 55 seconds | A further 1 minute | Critical |

These are initial thresholds tied to worker request caps, not measured latency
SLOs. A scrape failure can indicate monitoring or network failure. Child-stage
failures are not counted again, and normal safety rejections are not job failures.
Queue-age, uncertain outcomes, full cost, capacity and recovery remain separate
Phase 3 acceptance work. Capture/tagging/audio flags stay unchanged.

## Payload and routing requirements

The future email route must preserve exact staging/service/alert/pipeline/severity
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

Checks cover 11 rule timing/recovery cases, 17 retired-scope/legacy routing cases,
offline-only rule rendering and a real local Alertmanager. The local notifier
must suppress owned firing/duplicate/recovery events while a legacy Slack
positive control still works. All HTTP delivery stays on localhost. Live
read-only route checks must confirm the owned scope reaches the empty guard
and unrelated staging/production routes retain their existing receivers.

The deletion of the receiver is reversible through Git, but restoring the old
configuration alone will not recover a retired integration/key. If rollback is
needed, keep rules inactive, restore the recoverable AWS secret only under an
explicit review, and use a newly reviewed credential/integration. Do not remove
the isolation guard while any old producer could emit this scope. No BytePlus,
AI, production or shared PagerDuty account change is included.
