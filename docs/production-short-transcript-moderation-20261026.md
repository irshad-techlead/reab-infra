# Production short-transcript moderation correction

A synthetic private single upload (byte 38826) remained unpublished when ASR returned a two-character fragment and legacy text moderation returned dummy error scores. The error was cached and could be reused on retry. No incomplete review callback was issued.

Pin the private production moderator to `sha256:443a3d0041f1fd90126fe8bc94a3f6973aea0c221c3cf5321c0984c676ccea61`, source `a732948ea60d59f00fd03c82970f372769d76cf4` from Ulearna-Tech/content_moderation#89. The candidate is based on the exact prior production source b75cbf6; later staging features are excluded.

Short text now receives actual provider review. Failed cached title/thumbnail/transcription decisions are reviewed again; valid rejection remains rejection and provider failure still holds publication. No settings, secrets, thresholds, endpoints or other application images change.

Validation: 27 failure-path tests, 4 readiness tests and Python compilation passed locally; GitHub run 40283460196 passed the full runtime/publication/language tests and image build. After rollout, verify database/ASR readiness and retry only the held private QA upload through its normal UI. Preserve the failed-attempt evidence.

Rollback: restore the prior digest `sha256:524ba53f015bf14da36e7de446d1573ce83fee492d9c1f225bd457c04941b937` in the same kustomization through GitOps.
