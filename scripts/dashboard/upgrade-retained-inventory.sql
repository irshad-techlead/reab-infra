-- Operator-only upgrade of the isolated dashboard database, before activation.
-- Never run on core. Use one dedicated batch connection that aborts and closes
-- on any error; never use --force. Verify the production namespace and stop
-- operator imports first. Advisory locking also fences background importers.
-- No identities, event counts, digests or compressed models are changed.
SET SESSION lock_wait_timeout=2;
SET SESSION max_statement_time=30;
DROP TEMPORARY TABLE IF EXISTS dashboard_inventory_upgrade_guard;
CREATE TEMPORARY TABLE dashboard_inventory_upgrade_guard (
 allowed TINYINT NOT NULL CHECK(allowed=1)
);
INSERT INTO dashboard_inventory_upgrade_guard VALUES(GET_LOCK('dashboard_privacy_v2',0)=1);
INSERT INTO dashboard_inventory_upgrade_guard
 SELECT COALESCE((SELECT blocked=0 AND operation_json IS NULL FROM dashboard_report_privacy WHERE id=1),FALSE);
DROP TEMPORARY TABLE IF EXISTS dashboard_inventory_upgrade_bytes;
CREATE TEMPORARY TABLE dashboard_inventory_upgrade_bytes (
 owner_id INT NOT NULL PRIMARY KEY, payload_bytes BIGINT UNSIGNED NOT NULL,
 row_count INT UNSIGNED NOT NULL, metadata_bytes INT UNSIGNED NOT NULL
);
INSERT INTO dashboard_inventory_upgrade_bytes
 SELECT i.owner_id,COALESCE(f.bytes,0)+COALESCE(m.payload_bytes,0)+OCTET_LENGTH(i.support_json),
  COALESCE(f.n,0),OCTET_LENGTH(i.support_json)
 FROM dashboard_retained_imports i
 LEFT JOIN (SELECT owner_id,COUNT(*) AS n,SUM(OCTET_LENGTH(event_json)+256) AS bytes FROM dashboard_retained_facts GROUP BY owner_id) f ON f.owner_id=i.owner_id
 LEFT JOIN dashboard_retained_read_models m ON m.owner_id=i.owner_id;
INSERT INTO dashboard_inventory_upgrade_guard
 SELECT COUNT(*)<=20000 AND COALESCE(SUM(payload_bytes),0)<=4294967296
  AND COALESCE(MAX(payload_bytes),0)<=100663296 AND COALESCE(MAX(metadata_bytes),0)<=1048576
 FROM dashboard_inventory_upgrade_bytes;
INSERT INTO dashboard_inventory_upgrade_guard
 SELECT COUNT(*)=0 FROM dashboard_inventory_upgrade_bytes b
 JOIN dashboard_retained_imports i USING(owner_id) WHERE b.row_count<>i.row_count;
ALTER TABLE dashboard_retained_imports MODIFY COLUMN support_json MEDIUMTEXT NOT NULL CHECK(JSON_VALID(support_json)),
 ALGORITHM=COPY, LOCK=SHARED;
START TRANSACTION;
SELECT id FROM dashboard_retained_budget WHERE id=1 FOR UPDATE;
UPDATE dashboard_retained_imports i
 JOIN dashboard_inventory_upgrade_bytes b USING(owner_id) SET i.payload_bytes=b.payload_bytes;
UPDATE dashboard_retained_budget SET used_bytes=(SELECT COALESCE(SUM(payload_bytes),0) FROM dashboard_retained_imports) WHERE id=1;
COMMIT;
DROP TEMPORARY TABLE dashboard_inventory_upgrade_bytes;
DROP TEMPORARY TABLE dashboard_inventory_upgrade_guard;
SELECT RELEASE_LOCK('dashboard_privacy_v2');
