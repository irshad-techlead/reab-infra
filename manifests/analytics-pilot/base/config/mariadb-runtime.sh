#!/bin/bash
# Sourced by the official MariaDB entrypoint after schema creation.
set -e
case "${DASHBOARD_DB_PASSWORD:-}" in
  ''|*[!A-Za-z0-9_-]*) echo 'Use a dedicated base64url runtime password' >&2; exit 1;;
esac
test "${#DASHBOARD_DB_PASSWORD}" -ge 32
case "${DASHBOARD_PRIVACY_DB_PASSWORD:-}" in
  ''|*[!A-Za-z0-9_-]*) echo 'Use a dedicated privacy operator password' >&2; exit 1;;
esac
test "${#DASHBOARD_PRIVACY_DB_PASSWORD}" -ge 32
docker_process_sql --database=dashboard <<SQL
CREATE USER IF NOT EXISTS 'dashboard_runtime'@'%' IDENTIFIED BY '${DASHBOARD_DB_PASSWORD}' REQUIRE SSL;
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'dashboard_runtime'@'%';
GRANT SELECT(id,blocked,generation,privacy_token) ON dashboard.dashboard_report_privacy TO 'dashboard_runtime'@'%';
GRANT SELECT ON dashboard.dashboard_measurement_projections TO 'dashboard_runtime'@'%';
CREATE USER IF NOT EXISTS 'dashboard_privacy'@'%' IDENTIFIED BY '${DASHBOARD_PRIVACY_DB_PASSWORD}' REQUIRE SSL;
GRANT SELECT,UPDATE ON dashboard.dashboard_report_privacy TO 'dashboard_privacy'@'%';
GRANT DELETE ON dashboard.dashboard_projection_revisions TO 'dashboard_privacy'@'%';
GRANT DELETE ON dashboard.dashboard_refresh_jobs TO 'dashboard_privacy'@'%';
GRANT UPDATE(status,result_json,error_code,lease_token,lease_until_ms) ON dashboard.dashboard_reports TO 'dashboard_privacy'@'%';
SQL
for dashboard_table in dashboard_report_owners dashboard_projection_revisions dashboard_report_admission dashboard_report_storage dashboard_reports dashboard_report_items dashboard_refresh_jobs; do
  docker_process_sql --database=dashboard <<SQL
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.${dashboard_table} TO 'dashboard_runtime'@'%';
SQL
done
