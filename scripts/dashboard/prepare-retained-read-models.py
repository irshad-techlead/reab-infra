"""Prepare the additive private staging read model; never activates flags."""
import argparse
import json
from pathlib import Path
import re
import subprocess

CONTEXT = "arn:aws:eks:eu-west-1:851725225123:cluster/reab"
ROOT = Path(__file__).resolve().parents[2]


def statements():
    schema = (ROOT / "manifests/analytics-pilot/base/config/report-store.sql").read_text()
    match = re.search(r"CREATE TABLE IF NOT EXISTS dashboard_retained_read_models \(.*?\) ENGINE=InnoDB;", schema, re.S)
    if not match:
        raise ValueError("Reviewed additive table definition missing")
    return match.group(0) + "\n" + "\n".join([
        "GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_retained_read_models TO 'dashboard_runtime'@'%';",
        "GRANT DELETE ON dashboard.dashboard_retained_read_models TO 'dashboard_privacy'@'%';",
    ])


def sql(payload):
    return subprocess.check_output([
        "kubectl", "--context", CONTEXT, "-n", "dashboard-analytics-staging", "exec", "-i",
        "statefulset/report-db", "--", "sh", "-c",
        'MYSQL_PWD="$MARIADB_ROOT_PASSWORD" mariadb --batch --skip-column-names -u root dashboard',
    ], input=payload, text=True, stderr=subprocess.DEVNULL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    account = json.loads(subprocess.check_output([
        "aws", "sts", "get-caller-identity", "--region", "eu-west-1"
    ], text=True, stderr=subprocess.DEVNULL))["Account"]
    if account != "851725225123":
        raise RuntimeError("Unexpected account")
    commands = statements()
    if not args.execute:
        print(json.dumps({"environment": "staging", "table": "dashboard_retained_read_models", "applied": False, "flags_changed": False}))
        return
    if sql("SELECT blocked FROM dashboard_report_privacy WHERE id=1;").strip() != "0":
        raise RuntimeError("Privacy operation must finish first")
    if sql("SELECT COUNT(*) FROM mysql.user WHERE Host='%' AND User IN ('dashboard_runtime','dashboard_privacy');").strip() != "2":
        raise RuntimeError("Existing scoped identities required")
    sql(commands)
    columns = sql("SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='dashboard' AND TABLE_NAME='dashboard_retained_read_models' ORDER BY ORDINAL_POSITION;").split()
    if columns != ["owner_id", "source_digest", "captured_ms", "sha256", "payload_bytes", "payload"]:
        raise RuntimeError("Unexpected serving schema")
    print(json.dumps({"environment": "staging", "table_prepared": True, "existing_scoped_roles_granted": True, "flags_changed": False, "new_resources": 0}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("Staging read-model preparation failed; inspect privately. No credentials printed.") from None
