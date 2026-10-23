-- Schema identity only; never run through the HTTP reader/processor credentials.
CREATE DATABASE IF NOT EXISTS analytics;
CREATE TABLE IF NOT EXISTS analytics.events (
 identity FixedString(64), fingerprint FixedString(64), producer LowCardinality(String), event_id String,
 actor_id UInt64, creator_id UInt64, content_id UInt64, content_type LowCardinality(String), type LowCardinality(String),
 occurred_ms UInt64, accepted_ms UInt64, surface LowCardinality(String), properties_json String, duration_seconds Float64,
 aggregate_key String, aggregate_version UInt64
) ENGINE=MergeTree ORDER BY (creator_id,occurred_ms,identity,accepted_ms,fingerprint)
TTL fromUnixTimestamp64Milli(toInt64(accepted_ms)) + INTERVAL 90 DAY DELETE;
-- Preserve the instrumentation dimensions for adoption/coverage reconciliation.
-- Old facts remain explicitly unknown; no platform history is fabricated.
ALTER TABLE analytics.events ADD COLUMN IF NOT EXISTS platform LowCardinality(String) DEFAULT 'unknown';
ALTER TABLE analytics.events ADD COLUMN IF NOT EXISTS app_version String DEFAULT '';
ALTER TABLE analytics.events ADD COLUMN IF NOT EXISTS measurement_policy LowCardinality(String) DEFAULT 'unknown';
CREATE TABLE IF NOT EXISTS analytics.event_identities (
 identity FixedString(64), fingerprint FixedString(64), accepted_ms UInt64
) ENGINE=MergeTree ORDER BY (identity,fingerprint)
TTL fromUnixTimestamp64Milli(toInt64(accepted_ms)) + INTERVAL 90 DAY DELETE;
CREATE TABLE IF NOT EXISTS analytics.event_conflicts (
 identity FixedString(64), detected_ms UInt64
) ENGINE=ReplacingMergeTree(detected_ms) ORDER BY identity;
CREATE TABLE IF NOT EXISTS analytics.batches (
 key String, sha256 FixedString(64), accepted_ms UInt64, processed_ms UInt64
) ENGINE=ReplacingMergeTree(processed_ms) ORDER BY key
TTL fromUnixTimestamp64Milli(toInt64(accepted_ms)) + INTERVAL 90 DAY DELETE;
CREATE TABLE IF NOT EXISTS analytics.tombstones (
 kind Enum8('actor'=1,'creator'=2,'content'=3), subject_id UInt64, content_type String, erased_ms UInt64
) ENGINE=ReplacingMergeTree(erased_ms) ORDER BY (kind,subject_id,content_type);
CREATE OR REPLACE VIEW analytics.canonical_events AS
SELECT identity, creator_id, occurred_ms, content_id, content_type, tupleElement(e,1) AS producer, tupleElement(e,2) AS event_id,
 tupleElement(e,3) AS actor_id, tupleElement(e,7) AS type,
 tupleElement(e,9) AS accepted_ms, tupleElement(e,10) AS surface, tupleElement(e,11) AS properties_json,
 tupleElement(e,12) AS duration_seconds, tupleElement(e,13) AS aggregate_key, tupleElement(e,14) AS aggregate_version,
 tupleElement(e,15) AS platform, tupleElement(e,16) AS app_version, tupleElement(e,17) AS measurement_policy
FROM (
 SELECT identity,creator_id,occurred_ms,content_id,content_type, argMin(tuple(producer,event_id,actor_id,creator_id,content_id,content_type,type,occurred_ms,accepted_ms,surface,properties_json,duration_seconds,aggregate_key,aggregate_version,platform,app_version,measurement_policy), tuple(accepted_ms,fingerprint,platform='unknown')) AS e
 FROM analytics.events WHERE identity NOT IN (SELECT identity FROM analytics.event_conflicts)
 GROUP BY creator_id,occurred_ms,content_id,content_type,identity HAVING uniqExact(fingerprint)=1
)
WHERE actor_id NOT IN (SELECT subject_id FROM analytics.tombstones WHERE kind='actor')
 AND creator_id NOT IN (SELECT subject_id FROM analytics.tombstones WHERE kind='creator')
 AND (content_type,content_id) NOT IN (SELECT content_type,subject_id FROM analytics.tombstones WHERE kind='content');
CREATE TABLE IF NOT EXISTS analytics.content_versions (
 owner_id UInt64, content_id UInt64, content_type LowCardinality(String), version UInt64,
 eligible UInt8, card_json String, checked_ms UInt64
) ENGINE=ReplacingMergeTree(version) ORDER BY (owner_id,content_type,content_id);
CREATE TABLE IF NOT EXISTS analytics.report_projections (
 owner_id UInt64, query_key FixedString(64), generated_ms UInt64, expires_ms UInt64, privacy_watermark_ms UInt64, payload_json String
) ENGINE=ReplacingMergeTree(generated_ms) ORDER BY (owner_id,query_key)
TTL fromUnixTimestamp64Milli(toInt64(expires_ms)) DELETE;

-- New tokens fence old projections; the legacy timestamp is no longer an authority.
ALTER TABLE analytics.report_projections ADD COLUMN IF NOT EXISTS privacy_generation String DEFAULT '';

-- Trusted database-trigger lifecycle states, independent of delivery order.
-- Keep the latest committed version per entity; conflicting event identities
-- cannot change authoritative lifecycle state.
CREATE OR REPLACE VIEW analytics.lifecycle_latest AS
SELECT aggregate_key,tupleElement(s,1) AS creator_id,tupleElement(s,2) AS actor_id,
 tupleElement(s,3) AS content_id,tupleElement(s,4) AS content_type,tupleElement(s,5) AS properties_json,
 tupleElement(s,6) AS aggregate_version,tupleElement(s,7) AS occurred_ms
FROM (SELECT aggregate_key,argMax(tuple(creator_id,actor_id,content_id,content_type,properties_json,aggregate_version,occurred_ms),
 tuple(aggregate_version,accepted_ms)) AS s FROM analytics.events
 WHERE producer='core' AND type='lifecycle.changed' AND identity NOT IN (SELECT identity FROM analytics.event_conflicts)
 GROUP BY aggregate_key);

ALTER TABLE analytics.report_projections ADD COLUMN IF NOT EXISTS lifecycle_generation String DEFAULT 'legacy';

-- Interactive reader sees canonical, tombstone-filtered facts through a read-only
-- definer view; no grants on events/identities or mutation permissions are needed.
CREATE OR REPLACE VIEW analytics.dashboard_measurements
DEFINER = publisher SQL SECURITY DEFINER AS
SELECT identity,producer,actor_id,creator_id,content_id,content_type,type,occurred_ms,accepted_ms,duration_seconds,properties_json,aggregate_key,aggregate_version,surface
FROM analytics.canonical_events
WHERE (content_id>0 AND content_type IN ('video','image','text','article','course'))
 OR type IN ('app.foreground','follow.created','follow.removed');
