# New public video tagging rollout

User authorization: 10 November 2026. Enable generation for new public videos
only after monitoring and staging acceptance. Keep recommendation traffic at
10% videos / 5% courses / 5% articles. No private, held, rejected, deleted,
archived, scheduled, pre-cutoff or historical content processing.

Staging's nine tagging settings now reference the existing backend-secrets keys
instead of the frozen 5 November manifest. Missing keys remain unset, and every
execution flag defaults off. This change alone does not activate generation.
Production already reads the same secret keys through envFrom. No IAM, provider
workflow, CDN rule, playback enrollment or credential changes are included.

Order:
1. Merge reviewed API and Admin staging PRs and verify the deployed images.
2. Validate this configuration-only change while all three flags remain false.
3. Prepare a fresh staging policy with new_public_only, exact QA owner/ID bounds,
   a timestamp cutoff, one-request allowance and expiry. Preserve its backup.
4. Test the actual Admin screen and one new safe upload, canonical categories/tags,
   Gorse and both vector collections. Verify excluded rows receive no executions.
   Restore the temporary scope after the test, retaining receipts/accounting.
5. Promote only the reviewed API/Admin changes after acceptance, then prepare a
   production policy from the current taxonomy/profile. Recompute production
   upload-time and max-ID cutoffs immediately before activation; leave legacy
   backfill disabled and owner scope open to all uploaders.
6. Initial production window: seven days; no more than 1,000 requests, 1,200,000,000
   media milliseconds, 30,000 reads, 60 polls per video and $1,000 reserved cost
   ($1 per request reservation). These are application limits, not an invoice or
   a provider spending guarantee. All new uploaders are eligible within the live
   window; once a guard stops work, pending cases remain visible for review.
7. Verify every ready production API replica, first new-upload result, indexing,
   exclusions and unchanged traffic. The provider failure investigation and CDN
   acceptance remain separate; do not mark the fifth old case passed.

Operational pause: disable tagging/admission/execution in the existing secret
and restart the backend through the approved deployment path. Preserve every
ledger, task ID, result and canonical label. Pending paid outcomes stay uncertain;
do not resubmit them or reset caps. On rollback restore only the selected values
if they still equal the applied configuration, preserving unrelated edits. A
config/image rollback never removes existing generated labels or index history.
