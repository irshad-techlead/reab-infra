-- Isolated schema owner only, after report-store.sql. The publisher/API role
-- receives no UPDATE on dashboard_report_privacy and no erasure/DDL privilege.
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_viewer_history TO 'dashboard_runtime'@'%';
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_viewer_history_progress TO 'dashboard_runtime'@'%';
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_lifecycle_checkpoint TO 'dashboard_runtime'@'%';
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_pending_erasure TO 'dashboard_runtime'@'%';
-- Lifecycle changes invalidate legacy SQL projections as well as CH revisions.
-- This role can prune these rows, but cannot insert/update legacy projections.
GRANT DELETE ON dashboard.dashboard_measurement_projections TO 'dashboard_runtime'@'%';

-- Retained imports are bounded private analytics state, never core business tables.
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_retained_facts TO 'dashboard_runtime'@'%';
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_retained_imports TO 'dashboard_runtime'@'%';
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_retained_jobs TO 'dashboard_runtime'@'%';
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_retained_budget TO 'dashboard_runtime'@'%';
GRANT SELECT ON dashboard.dashboard_retained_tombstones TO 'dashboard_runtime'@'%';
GRANT SELECT,INSERT,DELETE ON dashboard.dashboard_retained_viewers TO 'dashboard_runtime'@'%';
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_retained_read_models TO 'dashboard_runtime'@'%';

-- Capture/project without runtime authority changes or operator baselines.
GRANT SELECT ON dashboard.dashboard_progress_control TO 'dashboard_runtime'@'%';
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_progress_budget TO 'dashboard_runtime'@'%';
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_progress_sessions TO 'dashboard_runtime'@'%';
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_progress_totals TO 'dashboard_runtime'@'%';
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_progress_daily TO 'dashboard_runtime'@'%';
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_progress_projection_queue TO 'dashboard_runtime'@'%';
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_progress_members TO 'dashboard_runtime'@'%';
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_progress_member_queue TO 'dashboard_runtime'@'%';
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_progress_journal TO 'dashboard_runtime'@'%';
