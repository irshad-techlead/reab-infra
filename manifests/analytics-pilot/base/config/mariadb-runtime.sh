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
case "${DASHBOARD_RETENTION_DB_PASSWORD:-}" in
  ''|*[!A-Za-z0-9_-]*) echo 'Use a dedicated retention password' >&2; exit 1;;
esac
test "${#DASHBOARD_RETENTION_DB_PASSWORD}" -ge 32
docker_process_sql --database=dashboard <<SQL
CREATE USER IF NOT EXISTS 'dashboard_runtime'@'%' IDENTIFIED BY '${DASHBOARD_DB_PASSWORD}' REQUIRE SSL;
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'dashboard_runtime'@'%';
GRANT SELECT(id,blocked,generation,privacy_token) ON dashboard.dashboard_report_privacy TO 'dashboard_runtime'@'%';
GRANT SELECT ON dashboard.dashboard_measurement_projections TO 'dashboard_runtime'@'%';
CREATE USER IF NOT EXISTS 'dashboard_privacy'@'%' IDENTIFIED BY '${DASHBOARD_PRIVACY_DB_PASSWORD}' REQUIRE SSL;
CREATE USER IF NOT EXISTS 'dashboard_retention'@'%' IDENTIFIED BY '${DASHBOARD_RETENTION_DB_PASSWORD}' REQUIRE SSL;
SQL
docker_process_sql --database=dashboard < /etc/analytics-config/privacy-runtime-grants.sql
for dashboard_table in dashboard_section_subscriptions dashboard_section_admission dashboard_report_owners dashboard_projection_revisions dashboard_report_admission dashboard_report_storage dashboard_reports dashboard_report_items dashboard_refresh_jobs; do
  docker_process_sql --database=dashboard <<SQL
GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.${dashboard_table} TO 'dashboard_runtime'@'%';
SQL
done

docker_process_sql --database=dashboard < /etc/analytics-config/report-collection-grants.sql

# Optional until the staging operator prepares the dedicated identities. These
# remain in the existing schema-owner secret for clean restores/bootstrap.
if test -n "${DASHBOARD_PROGRESS_DB_PASSWORD:-}${DASHBOARD_PROGRESS_OPERATOR_DB_PASSWORD:-}${DASHBOARD_PROGRESS_RELAY_DB_PASSWORD:-}"; then
  for dashboard_progress_password in "$DASHBOARD_PROGRESS_DB_PASSWORD" "$DASHBOARD_PROGRESS_OPERATOR_DB_PASSWORD" "$DASHBOARD_PROGRESS_RELAY_DB_PASSWORD"; do
    case "$dashboard_progress_password" in
      ''|*[!A-Za-z0-9_-]*) echo 'Dedicated progress password required' >&2; exit 1;;
    esac
    test "${#dashboard_progress_password}" -ge 32
  done
  docker_process_sql --database=dashboard <<SQL
CREATE USER IF NOT EXISTS 'dashboard_progress'@'%' IDENTIFIED BY '${DASHBOARD_PROGRESS_DB_PASSWORD}' REQUIRE SSL;
CREATE USER IF NOT EXISTS 'dashboard_progress_operator'@'%' IDENTIFIED BY '${DASHBOARD_PROGRESS_OPERATOR_DB_PASSWORD}' REQUIRE SSL;
CREATE USER IF NOT EXISTS 'dashboard_progress_relay'@'%' IDENTIFIED BY '${DASHBOARD_PROGRESS_RELAY_DB_PASSWORD}' REQUIRE SSL;
SQL
  docker_process_sql --database=dashboard < /etc/analytics-config/progress-runtime-grants.sql
fi
