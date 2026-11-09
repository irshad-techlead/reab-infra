-- Apply ONLY to the dedicated dashboard serving database, never the core DB.
-- MariaDB 10.6+ (SKIP LOCKED); schema owner applies DDL, runtime has DML only.
CREATE TABLE IF NOT EXISTS dashboard_report_owners (
  owner_id INT NOT NULL PRIMARY KEY
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS dashboard_projection_revisions (
 owner_id INT NOT NULL, query_key CHAR(64) CHARACTER SET ascii NOT NULL,
 generated_ms BIGINT UNSIGNED NOT NULL, expires_ms BIGINT UNSIGNED NOT NULL,
 PRIMARY KEY(owner_id,query_key), KEY projection_revision_expiry(expires_ms)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS dashboard_report_admission (
  bucket_ms BIGINT UNSIGNED NOT NULL PRIMARY KEY,
  used INT UNSIGNED NOT NULL DEFAULT 0
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS dashboard_report_storage (
 id TINYINT UNSIGNED NOT NULL PRIMARY KEY, used_bytes BIGINT UNSIGNED NOT NULL DEFAULT 0
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS dashboard_report_privacy (
 id TINYINT UNSIGNED NOT NULL PRIMARY KEY, blocked BOOLEAN NOT NULL DEFAULT FALSE
) ENGINE=InnoDB;
INSERT IGNORE INTO dashboard_report_privacy (id,blocked) VALUES (1,FALSE);
ALTER TABLE dashboard_report_privacy ADD COLUMN IF NOT EXISTS generation BIGINT UNSIGNED NOT NULL DEFAULT 0;
ALTER TABLE dashboard_report_privacy ADD COLUMN IF NOT EXISTS privacy_token VARCHAR(64) CHARACTER SET ascii NOT NULL DEFAULT '';
ALTER TABLE dashboard_report_privacy ADD COLUMN IF NOT EXISTS operation_json TEXT NULL;
UPDATE dashboard_report_privacy SET privacy_token=CONCAT(generation,':',UUID()) WHERE privacy_token='';

CREATE TABLE IF NOT EXISTS dashboard_reports (
  id CHAR(36) CHARACTER SET ascii NOT NULL PRIMARY KEY,
  owner_id INT NOT NULL,
  cache_key CHAR(64) CHARACTER SET ascii NOT NULL,
  query_json JSON NOT NULL,
  status ENUM('queued','running','ready','failed') NOT NULL,
  created_ms BIGINT UNSIGNED NOT NULL,
  expires_ms BIGINT UNSIGNED NOT NULL,
  attempts TINYINT UNSIGNED NOT NULL DEFAULT 0,
  lease_until_ms BIGINT UNSIGNED NULL,
  lease_token CHAR(36) CHARACTER SET ascii NULL,
  error_code VARCHAR(64) NULL,
  result_json MEDIUMTEXT NULL,
  storage_bytes BIGINT UNSIGNED NOT NULL DEFAULT 0,
  UNIQUE KEY uq_dashboard_cache(cache_key),
  KEY idx_dashboard_owner_created(owner_id,created_ms),
  KEY idx_dashboard_claim(status,created_ms),
  KEY idx_dashboard_expiry(expires_ms)
) ENGINE=InnoDB;
ALTER TABLE dashboard_reports ADD COLUMN IF NOT EXISTS storage_bytes BIGINT UNSIGNED NOT NULL DEFAULT 0;
ALTER TABLE dashboard_reports ADD COLUMN IF NOT EXISTS next_attempt_ms BIGINT UNSIGNED NOT NULL DEFAULT 0;
ALTER TABLE dashboard_reports ADD COLUMN IF NOT EXISTS delivery_kind ENUM('report','interactive') NOT NULL DEFAULT 'report';
CREATE TABLE IF NOT EXISTS dashboard_refresh_jobs (
 report_id CHAR(36) CHARACTER SET ascii NOT NULL PRIMARY KEY,
 phase ENUM('pending','seeded','ready','failed') NOT NULL DEFAULT 'pending',
 created_ms BIGINT UNSIGNED NOT NULL, next_attempt_ms BIGINT UNSIGNED NOT NULL,
 lease_token CHAR(36) CHARACTER SET ascii NULL, lease_until_ms BIGINT UNSIGNED NULL,
 export_attempts TINYINT UNSIGNED NOT NULL DEFAULT 0, build_attempts TINYINT UNSIGNED NOT NULL DEFAULT 0,
 seed_json MEDIUMTEXT NULL, seed_bytes INT UNSIGNED NOT NULL DEFAULT 0,
 error_code VARCHAR(32) CHARACTER SET ascii NULL,
 CHECK (seed_bytes<=1048576),
 CHECK ((seed_json IS NULL AND seed_bytes=0) OR (seed_json IS NOT NULL AND JSON_VALID(seed_json) AND seed_bytes=OCTET_LENGTH(seed_json))),
 KEY refresh_claim(phase,next_attempt_ms,created_ms),
 CONSTRAINT fk_dashboard_refresh_report FOREIGN KEY(report_id) REFERENCES dashboard_reports(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE IF NOT EXISTS dashboard_report_items (
  report_id CHAR(36) CHARACTER SET ascii NOT NULL,
  content_type VARCHAR(12) CHARACTER SET ascii NOT NULL,
  content_id INT NOT NULL,
  published_at BIGINT UNSIGNED NOT NULL,
  views BIGINT UNSIGNED NULL,
  viewers BIGINT UNSIGNED NULL,
  follows BIGINT UNSIGNED NULL,
  likes BIGINT UNSIGNED NULL,
  comments BIGINT UNSIGNED NULL,
  reposts BIGINT UNSIGNED NULL,
  shares BIGINT UNSIGNED NULL,
  card_json TEXT NOT NULL,
  PRIMARY KEY(report_id,content_type,content_id),
  KEY idx_dashboard_publication(report_id,published_at,content_type,content_id),
  KEY idx_dashboard_views(report_id,views,content_type,content_id),
  KEY idx_dashboard_viewers(report_id,viewers,content_type,content_id),
  KEY idx_dashboard_follows(report_id,follows,content_type,content_id),
  KEY idx_dashboard_likes(report_id,likes,content_type,content_id),
  KEY idx_dashboard_comments(report_id,comments,content_type,content_id),
  KEY idx_dashboard_reposts(report_id,reposts,content_type,content_id),
  KEY idx_dashboard_shares(report_id,shares,content_type,content_id),
  CONSTRAINT fk_dashboard_report_items FOREIGN KEY(report_id) REFERENCES dashboard_reports(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Private collection -> delivery boundary. Writer is a separate trusted processing role;
-- Active section filters only. Prepared analytical results reuse dashboard_reports;
-- no event payloads, client report IDs, or duplicate result store are introduced.
CREATE TABLE IF NOT EXISTS dashboard_section_subscriptions (
 query_key CHAR(64) CHARACTER SET ascii NOT NULL PRIMARY KEY,
 owner_id INT NOT NULL,
 query_json JSON NOT NULL,
 active_until_ms BIGINT UNSIGNED NOT NULL,
 next_refresh_ms BIGINT UNSIGNED NOT NULL,
 lease_token CHAR(36) CHARACTER SET ascii NULL,
 lease_until_ms BIGINT UNSIGNED NULL,
 attempts TINYINT UNSIGNED NOT NULL DEFAULT 0,
 error_code VARCHAR(32) CHARACTER SET ascii NULL,
 KEY section_refresh_due(next_refresh_ms,active_until_ms),
 KEY section_refresh_owner(owner_id),
 KEY section_refresh_expiry(active_until_ms),
 CHECK (OCTET_LENGTH(query_json)<=2048)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS dashboard_erasure_jobs (
 control_key CHAR(64) CHARACTER SET ascii NOT NULL PRIMARY KEY,
 created_ms BIGINT UNSIGNED NOT NULL,
 progress_json TEXT NOT NULL CHECK(JSON_VALID(progress_json) AND OCTET_LENGTH(progress_json)<=65536)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS dashboard_retention_state (
 id TINYINT UNSIGNED NOT NULL PRIMARY KEY,
 created_ms BIGINT UNSIGNED NOT NULL,
 progress_json TEXT NOT NULL CHECK(JSON_VALID(progress_json) AND OCTET_LENGTH(progress_json)<=65536)
) ENGINE=InnoDB;

-- report API/worker need SELECT only on this table. No public ingestion endpoint writes it.
CREATE TABLE IF NOT EXISTS dashboard_measurement_projections (
  owner_id BIGINT UNSIGNED NOT NULL,
  query_key CHAR(64) NOT NULL,
  generated_ms BIGINT UNSIGNED NOT NULL,
  expires_ms BIGINT UNSIGNED NOT NULL,
  payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)),
  PRIMARY KEY (owner_id, query_key),
  KEY measurement_expiry (expires_ms)
) ENGINE=InnoDB;

-- Persistent, private first-observed viewer state. Owner/actor IDs never appear
-- in reporting JSON. Runtime writes occur only under dashboard_privacy_v2.
CREATE TABLE IF NOT EXISTS dashboard_viewer_history (
 owner_id INT NOT NULL, actor_id INT NOT NULL, first_ms BIGINT UNSIGNED NOT NULL, updated_ms BIGINT UNSIGNED NOT NULL,
 PRIMARY KEY(owner_id,actor_id), KEY idx_viewer_history_actor(actor_id,owner_id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS dashboard_lifecycle_checkpoint (
 id TINYINT PRIMARY KEY, fingerprint CHAR(64) CHARACTER SET ascii NOT NULL, checked_ms BIGINT UNSIGNED NOT NULL
) ENGINE=InnoDB;

INSERT IGNORE INTO dashboard_lifecycle_checkpoint(id,fingerprint,checked_ms) VALUES(1,REPEAT('0',64),0);
CREATE TABLE IF NOT EXISTS dashboard_pending_erasure (
 control_key CHAR(64) CHARACTER SET ascii PRIMARY KEY,record_json JSON NOT NULL,created_ms BIGINT UNSIGNED NOT NULL,
 completed_ms BIGINT UNSIGNED NULL,KEY idx_pending_erasure(completed_ms,created_ms)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS dashboard_viewer_history_progress (
 owner_id INT PRIMARY KEY,checked_ms BIGINT UNSIGNED NOT NULL,status VARCHAR(16) CHARACTER SET ascii NOT NULL
) ENGINE=InnoDB;

-- Per-entity checkpoints prevent unrelated lifecycle changes invalidating all owners.
ALTER TABLE dashboard_lifecycle_checkpoint ADD COLUMN IF NOT EXISTS states_json LONGTEXT NULL CHECK (states_json IS NULL OR JSON_VALID(states_json));

-- Cold reads and internal refreshes only; prepared reads do not consume quota.
CREATE TABLE IF NOT EXISTS dashboard_section_admission (
 owner_id INT UNSIGNED NOT NULL, bucket_ms BIGINT UNSIGNED NOT NULL, used INT UNSIGNED NOT NULL DEFAULT 0,
 PRIMARY KEY(owner_id,bucket_ms), KEY section_admission_expiry(bucket_ms)
) ENGINE=InnoDB;

-- Retained operational facts in a stable analytics format. Private actor IDs are
-- indexed for erasure; imports publish facts and their verified checkpoint in
-- one transaction. No new infrastructure component is required.
CREATE TABLE IF NOT EXISTS dashboard_retained_facts (
 owner_id INT NOT NULL, identity CHAR(64) CHARACTER SET ascii NOT NULL,
 actor_id INT NOT NULL, content_type VARCHAR(12) CHARACTER SET ascii NOT NULL,
 content_id INT NOT NULL, occurred_ms BIGINT UNSIGNED NOT NULL,
 event_json TEXT NOT NULL CHECK(JSON_VALID(event_json) AND OCTET_LENGTH(event_json)<=8192),
 PRIMARY KEY(owner_id,identity), KEY retained_actor(actor_id,owner_id),
 KEY retained_content(content_type,content_id,owner_id), KEY retained_period(owner_id,occurred_ms),
 KEY retained_identity(identity,owner_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE IF NOT EXISTS dashboard_retained_imports (
 owner_id INT NOT NULL PRIMARY KEY, from_ms BIGINT UNSIGNED NOT NULL,
 captured_ms BIGINT UNSIGNED NOT NULL, privacy_token VARCHAR(64) CHARACTER SET ascii NOT NULL,
 source_revision VARCHAR(32) CHARACTER SET ascii NOT NULL, row_count INT UNSIGNED NOT NULL,
 payload_bytes INT UNSIGNED NOT NULL, digest CHAR(64) CHARACTER SET ascii NOT NULL,
 support_json MEDIUMTEXT NOT NULL CHECK(JSON_VALID(support_json)),
 source_sequence BIGINT UNSIGNED NOT NULL DEFAULT 0
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS dashboard_retained_viewers (
 owner_id INT NOT NULL,actor_id INT NOT NULL,first_ms BIGINT UNSIGNED NOT NULL,
 PRIMARY KEY(owner_id,actor_id),KEY retained_viewer_actor(actor_id,owner_id)
) ENGINE=InnoDB;
-- Replaceable, private background aggregates. Source facts remain the
-- reconciliation authority. Compressed payloads are charged at decoded size.
CREATE TABLE IF NOT EXISTS dashboard_retained_read_models (
 owner_id INT NOT NULL PRIMARY KEY,
 source_digest CHAR(64) CHARACTER SET ascii NOT NULL,
 captured_ms BIGINT UNSIGNED NOT NULL,
 sha256 CHAR(64) CHARACTER SET ascii NOT NULL,
 payload_bytes INT UNSIGNED NOT NULL,
 payload LONGBLOB NOT NULL
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS dashboard_retained_jobs (
 owner_id INT NOT NULL PRIMARY KEY, next_attempt_ms BIGINT UNSIGNED NOT NULL,
 completed_ms BIGINT UNSIGNED NULL, attempts TINYINT UNSIGNED NOT NULL DEFAULT 0,
 active_until_ms BIGINT UNSIGNED NOT NULL DEFAULT 0,
 error_code VARCHAR(64) CHARACTER SET ascii NULL,
 KEY retained_due(next_attempt_ms,owner_id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS dashboard_retained_budget (
 id TINYINT NOT NULL PRIMARY KEY, used_bytes BIGINT UNSIGNED NOT NULL DEFAULT 0
) ENGINE=InnoDB;
INSERT IGNORE INTO dashboard_retained_budget(id,used_bytes) VALUES(1,0);
CREATE TABLE IF NOT EXISTS dashboard_retained_tombstones (
 control_key CHAR(64) CHARACTER SET ascii NOT NULL PRIMARY KEY,
 record_json TEXT NOT NULL CHECK(JSON_VALID(record_json)), created_ms BIGINT UNSIGNED NOT NULL
) ENGINE=InnoDB;

-- The progress processor owns session state; public counters are a separately
-- acknowledged business projection. No HTTP heartbeat writes the core ledger.
CREATE TABLE IF NOT EXISTS dashboard_progress_control (
 id TINYINT NOT NULL PRIMARY KEY, mode VARCHAR(16) CHARACTER SET ascii NOT NULL DEFAULT 'disabled',
 epoch CHAR(36) CHARACTER SET ascii NOT NULL, cutover_ms BIGINT UNSIGNED NOT NULL,
 source_after BIGINT UNSIGNED NOT NULL DEFAULT 0, source_rows BIGINT UNSIGNED NOT NULL DEFAULT 0,
 source_created_ms BIGINT UNSIGNED NOT NULL DEFAULT 0,
 baseline_after BIGINT UNSIGNED NOT NULL DEFAULT 0, phase VARCHAR(16) CHARACTER SET ascii NOT NULL DEFAULT 'initialized'
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS dashboard_progress_budget (
 id TINYINT NOT NULL PRIMARY KEY, session_rows INT UNSIGNED NOT NULL DEFAULT 0,
 member_rows INT UNSIGNED NOT NULL DEFAULT 0, journal_bytes BIGINT UNSIGNED NOT NULL DEFAULT 0
) ENGINE=InnoDB;
INSERT IGNORE INTO dashboard_progress_budget(id) VALUES(1);
CREATE TABLE IF NOT EXISTS dashboard_progress_sessions (
 session_key CHAR(64) CHARACTER SET ascii NOT NULL PRIMARY KEY,
 actor_id INT NOT NULL, owner_id INT NOT NULL, byte_id INT NOT NULL,
 content_type VARCHAR(12) CHARACTER SET ascii NOT NULL, duration_seconds DOUBLE NOT NULL,
 first_ms BIGINT UNSIGNED NOT NULL, observed_ms BIGINT UNSIGNED NOT NULL,
 position_seconds DOUBLE NOT NULL, maximum_seconds DOUBLE NOT NULL,
 bonus_booked SMALLINT UNSIGNED NOT NULL, baseline_booked SMALLINT UNSIGNED NOT NULL DEFAULT 0, reveal_seconds INT UNSIGNED NOT NULL,
 event_key CHAR(64) CHARACTER SET ascii NOT NULL,
 source_row_id BIGINT UNSIGNED NULL,
 view_session_id VARCHAR(255) NOT NULL DEFAULT '',
 KEY progress_owner_period(owner_id,first_ms), KEY progress_actor(actor_id,byte_id),
 KEY progress_content(byte_id), KEY progress_expiry(first_ms)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS dashboard_progress_totals (
 byte_id INT NOT NULL PRIMARY KEY, owner_id INT NOT NULL,
 views BIGINT UNSIGNED NOT NULL DEFAULT 0, booked BIGINT UNSIGNED NOT NULL DEFAULT 0,
 version BIGINT UNSIGNED NOT NULL DEFAULT 0
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS dashboard_progress_daily (
 byte_id INT NOT NULL, day DATE NOT NULL,
 views BIGINT UNSIGNED NOT NULL DEFAULT 0, booked BIGINT UNSIGNED NOT NULL DEFAULT 0,
 PRIMARY KEY(byte_id,day), KEY progress_daily_expiry(day)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS dashboard_progress_projection_queue (
 byte_id INT NOT NULL PRIMARY KEY, version BIGINT UNSIGNED NOT NULL,
 due_ms BIGINT UNSIGNED NOT NULL, attempts TINYINT UNSIGNED NOT NULL DEFAULT 0,
 KEY progress_projection_due(due_ms,byte_id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS dashboard_progress_members (
 member_key CHAR(64) CHARACTER SET ascii NOT NULL PRIMARY KEY,
 feed_session_id VARCHAR(255) NOT NULL,
 actor_id INT NOT NULL, byte_id INT NOT NULL, owner_id INT NOT NULL,
 session_key CHAR(64) CHARACTER SET ascii NOT NULL,
 view_session_id VARCHAR(255) NOT NULL DEFAULT '',
 content_type VARCHAR(12) CHARACTER SET ascii NOT NULL,
 observed_ms BIGINT UNSIGNED NOT NULL, position_seconds DOUBLE NOT NULL,
 maximum_seconds DOUBLE NOT NULL, duration_seconds DOUBLE NOT NULL,
 event_key CHAR(64) CHARACTER SET ascii NOT NULL, version BIGINT UNSIGNED NOT NULL DEFAULT 1,
 feedback_session_key CHAR(64) CHARACTER SET ascii NULL,
 KEY progress_member_actor(actor_id,byte_id), KEY progress_member_owner(owner_id,byte_id),
 KEY progress_member_expiry(observed_ms,member_key)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS dashboard_progress_member_queue (
 member_key CHAR(64) CHARACTER SET ascii NOT NULL PRIMARY KEY,
 version BIGINT UNSIGNED NOT NULL, due_ms BIGINT UNSIGNED NOT NULL, attempts TINYINT UNSIGNED NOT NULL DEFAULT 0,
 KEY progress_member_due(due_ms,member_key)
) ENGINE=InnoDB;

-- Progress is acknowledged after this replay journal and session state commit
-- together. An optional analytics admission pause cannot discard business state.
CREATE TABLE IF NOT EXISTS dashboard_progress_journal (
 id CHAR(36) CHARACTER SET ascii NOT NULL PRIMARY KEY,
 actor_id INT NOT NULL, created_ms BIGINT UNSIGNED NOT NULL,
 payload_json MEDIUMTEXT NOT NULL CHECK(JSON_VALID(payload_json) AND OCTET_LENGTH(payload_json)<=1048576),
 payload_bytes INT UNSIGNED NOT NULL, due_ms BIGINT UNSIGNED NOT NULL,
 attempts TINYINT UNSIGNED NOT NULL DEFAULT 0,
 KEY progress_journal_due(due_ms,id), KEY progress_journal_actor(actor_id,id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS dashboard_progress_baselines (
 byte_id INT NOT NULL PRIMARY KEY, owner_id INT NOT NULL,
 epoch CHAR(36) CHARACTER SET ascii NOT NULL, captured_ms BIGINT UNSIGNED NOT NULL,
 counters_json TEXT NOT NULL CHECK(JSON_VALID(counters_json)),
 KEY progress_baseline_owner(owner_id,byte_id)
) ENGINE=InnoDB;
