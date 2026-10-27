-- Schema owner only, after creating both dedicated TLS users. No passwords,
-- DDL, grant option, core DB, report payload or archive access is granted here.
GRANT SELECT(id,blocked,generation,privacy_token) ON dashboard.dashboard_report_privacy TO 'dashboard_progress'@'%';
GRANT SELECT ON dashboard.dashboard_retained_tombstones TO 'dashboard_progress'@'%';
GRANT SELECT(id,mode,cutover_ms) ON dashboard.dashboard_progress_control TO 'dashboard_progress'@'%';
GRANT SELECT,INSERT,UPDATE ON dashboard.dashboard_progress_budget TO 'dashboard_progress'@'%';
GRANT SELECT,INSERT,UPDATE ON dashboard.dashboard_progress_sessions TO 'dashboard_progress'@'%';
GRANT SELECT,INSERT,UPDATE ON dashboard.dashboard_progress_totals TO 'dashboard_progress'@'%';
GRANT SELECT,INSERT,UPDATE ON dashboard.dashboard_progress_daily TO 'dashboard_progress'@'%';
GRANT SELECT,INSERT,UPDATE ON dashboard.dashboard_progress_projection_queue TO 'dashboard_progress'@'%';
GRANT SELECT,INSERT,UPDATE ON dashboard.dashboard_progress_members TO 'dashboard_progress'@'%';
GRANT SELECT,INSERT,UPDATE ON dashboard.dashboard_progress_member_queue TO 'dashboard_progress'@'%';
GRANT SELECT,INSERT,UPDATE ON dashboard.dashboard_viewer_history TO 'dashboard_progress'@'%';

GRANT SELECT(id,blocked,generation,privacy_token) ON dashboard.dashboard_report_privacy TO 'dashboard_progress_operator'@'%';
GRANT SELECT ON dashboard.dashboard_retained_tombstones TO 'dashboard_progress_operator'@'%';
GRANT SELECT,INSERT,UPDATE ON dashboard.dashboard_progress_control TO 'dashboard_progress_operator'@'%';
GRANT SELECT,INSERT,UPDATE ON dashboard.dashboard_progress_budget TO 'dashboard_progress_operator'@'%';
GRANT SELECT,INSERT,UPDATE ON dashboard.dashboard_progress_sessions TO 'dashboard_progress_operator'@'%';
GRANT SELECT,INSERT,UPDATE ON dashboard.dashboard_progress_members TO 'dashboard_progress_operator'@'%';
GRANT SELECT,INSERT ON dashboard.dashboard_progress_baselines TO 'dashboard_progress_operator'@'%';

-- The existing transport relay reads only its journal and accounting. No core
-- counters, sessions, report payloads, authority changes or DDL are available.
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'dashboard_progress_relay'@'%';
GRANT SELECT(id,blocked,generation,privacy_token) ON dashboard.dashboard_report_privacy TO 'dashboard_progress_relay'@'%';
GRANT SELECT(id,mode) ON dashboard.dashboard_progress_control TO 'dashboard_progress_relay'@'%';
GRANT SELECT,DELETE ON dashboard.dashboard_progress_journal TO 'dashboard_progress_relay'@'%';
GRANT UPDATE(attempts,due_ms) ON dashboard.dashboard_progress_journal TO 'dashboard_progress_relay'@'%';
GRANT SELECT(id,journal_bytes),UPDATE(journal_bytes) ON dashboard.dashboard_progress_budget TO 'dashboard_progress_relay'@'%';
