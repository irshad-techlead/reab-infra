-- Schema owner only, after report-store.sql and dedicated user creation.
-- No password, DDL, business database or runtime grant-option access.
GRANT SELECT,UPDATE ON dashboard.dashboard_report_privacy TO 'dashboard_privacy'@'%';
GRANT DELETE ON dashboard.dashboard_projection_revisions TO 'dashboard_privacy'@'%';
GRANT DELETE ON dashboard.dashboard_refresh_jobs TO 'dashboard_privacy'@'%';
GRANT DELETE ON dashboard.dashboard_section_subscriptions TO 'dashboard_privacy'@'%';
GRANT DELETE ON dashboard.dashboard_report_items TO 'dashboard_privacy'@'%';
GRANT DELETE ON dashboard.dashboard_measurement_projections TO 'dashboard_privacy'@'%';
GRANT SELECT(id),UPDATE(used_bytes) ON dashboard.dashboard_report_storage TO 'dashboard_privacy'@'%';
GRANT SELECT,INSERT,UPDATE ON dashboard.dashboard_erasure_jobs TO 'dashboard_privacy'@'%';
GRANT UPDATE(status,result_json,storage_bytes,error_code,lease_token,lease_until_ms) ON dashboard.dashboard_reports TO 'dashboard_privacy'@'%';
GRANT SELECT,INSERT,UPDATE ON dashboard.dashboard_retention_state TO 'dashboard_retention'@'%';

-- Collection-history schema must exist before enabling its flag.
GRANT DELETE ON dashboard.dashboard_viewer_history TO 'dashboard_privacy'@'%';
GRANT DELETE ON dashboard.dashboard_viewer_history_progress TO 'dashboard_privacy'@'%';
GRANT SELECT(owner_id,actor_id) ON dashboard.dashboard_viewer_history TO 'dashboard_privacy'@'%';
GRANT SELECT(owner_id) ON dashboard.dashboard_viewer_history_progress TO 'dashboard_privacy'@'%';
GRANT SELECT,UPDATE ON dashboard.dashboard_pending_erasure TO 'dashboard_privacy'@'%';

GRANT SELECT,DELETE ON dashboard.dashboard_retained_facts TO 'dashboard_privacy'@'%';
GRANT SELECT,UPDATE,DELETE ON dashboard.dashboard_retained_imports TO 'dashboard_privacy'@'%';
GRANT SELECT,UPDATE,DELETE ON dashboard.dashboard_retained_jobs TO 'dashboard_privacy'@'%';
GRANT SELECT(id),UPDATE(used_bytes) ON dashboard.dashboard_retained_budget TO 'dashboard_privacy'@'%';
GRANT INSERT ON dashboard.dashboard_retained_tombstones TO 'dashboard_privacy'@'%';
GRANT SELECT(owner_id,actor_id),DELETE ON dashboard.dashboard_retained_viewers TO 'dashboard_privacy'@'%';
GRANT DELETE ON dashboard.dashboard_retained_read_models TO 'dashboard_privacy'@'%';

GRANT SELECT(id) ON dashboard.dashboard_progress_control TO 'dashboard_privacy'@'%';
GRANT SELECT,UPDATE ON dashboard.dashboard_progress_budget TO 'dashboard_privacy'@'%';
GRANT SELECT,DELETE ON dashboard.dashboard_progress_sessions TO 'dashboard_privacy'@'%';
GRANT SELECT,DELETE ON dashboard.dashboard_progress_members TO 'dashboard_privacy'@'%';
GRANT SELECT,DELETE ON dashboard.dashboard_progress_totals TO 'dashboard_privacy'@'%';
GRANT SELECT(byte_id),DELETE ON dashboard.dashboard_progress_daily TO 'dashboard_privacy'@'%';
GRANT SELECT(byte_id),DELETE ON dashboard.dashboard_progress_projection_queue TO 'dashboard_privacy'@'%';
GRANT SELECT,DELETE ON dashboard.dashboard_progress_member_queue TO 'dashboard_privacy'@'%';
GRANT SELECT,UPDATE,DELETE ON dashboard.dashboard_progress_journal TO 'dashboard_privacy'@'%';
GRANT SELECT(byte_id,owner_id),DELETE ON dashboard.dashboard_progress_baselines TO 'dashboard_privacy'@'%';
