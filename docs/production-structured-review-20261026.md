# Structured moderation response correction

Byte 39062 remained held after the vision provider refused frame 0 twice and the moderator parsed the refusal as JSON. Pin the private production moderator to sha256:b14766882ada24ef9e6bbb1c2989bc9a09f928e43b7d8fcd149e548643f156e3, tested source ea4cd41db4c78d04cb7be4251bca8698e52965b0 from content_moderation#93. The candidate derives from exact current production a732948, excluding later staging features.

Text/vision use the existing complete score schema through Structured Outputs. Refusals and partial/malformed results stay unpublished with safe typed errors; explicit refusals are not retried with alternate prompts. Existing-score retries complete actual review instead of randomly skipping by user trust. Models, prompts and decision thresholds are preserved.

Validation: CI 40320067174 passed 76 runtime/failure/schema/publication/language tests and built the image. Synthetic live gpt-4o/gpt-4o-mini requests both accepted the strict schema. Roll out through GitOps, verify readiness, then retry only the named failed post through its normal publishing UI and verify full review/callback completion. Backend #1231 separately adds clear refusal/incomplete-review messages.

Rollback: restore sha256:443a3d0041f1fd90126fe8bc94a3f6973aea0c221c3cf5321c0984c676ccea61. No secrets, application image tags, routes or policy settings change.
