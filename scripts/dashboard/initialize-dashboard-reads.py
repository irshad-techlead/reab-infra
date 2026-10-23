"""Prepare additive staging dashboard read prerequisites; preview by default.

Does not deploy code, enable flags, rotate keys, or touch production. Copies only
the existing read-only ClickHouse password into the existing staging API secret.
"""

import argparse
import json
from pathlib import Path
import subprocess
import uuid
import http.client
import socket
import ssl
import time

CONTEXT = "arn:aws:eks:eu-west-1:851725225123:cluster/reab"
NAMESPACE = "dashboard-analytics-staging"
ROOT = Path(__file__).resolve().parents[2]


def aws(*args, input=None):
    return subprocess.check_output(
        ["aws", *args, "--region", "eu-west-1"], input=input, text=True,
        stderr=subprocess.DEVNULL,
    )


def kube_exec(workload, command, payload):
    return subprocess.check_output(
        ["kubectl", "--context", CONTEXT, "-n", NAMESPACE, "exec", "-i", workload,
         "--", *command], input=payload, text=True, stderr=subprocess.DEVNULL,
    )


def apply_view(view):
    """Temporary localhost-only tunnel; verify the pod's real DNS name and CA.
    No admin password or disabled certificate checks are needed: the schema
    identity is allowed only on the server's loopback interface.
    """
    host = "clickhouse.dashboard-analytics-staging.svc.cluster.local"
    context = ssl.create_default_context(cafile=ROOT / "manifests/apps/staging/backend/dashboard-ca.crt")
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    with socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        port = reserve.getsockname()[1]
    tunnel = subprocess.Popen(["kubectl", "--context", CONTEXT, "-n", NAMESPACE,
                               "port-forward", "statefulset/clickhouse", f"{port}:8443",
                               "--address", "127.0.0.1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    connection = http.client.HTTPSConnection(host, context=context, timeout=10)
    try:
        deadline = time.monotonic() + 15
        while True:
            if tunnel.poll() is not None:
                raise RuntimeError("Staging schema tunnel unavailable")
            try:
                raw = socket.create_connection(("127.0.0.1", port), timeout=2)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Staging schema tunnel deadline") from None
                time.sleep(0.2)
        try:
            connection.sock = context.wrap_socket(raw, server_hostname=host)
        except Exception:
            raw.close()
            raise
        connection.request("POST", "/?database=analytics", body=view.encode(), headers={"Content-Type": "text/plain"})
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError("Staging schema view refused")
        response.read(1024)
    finally:
        connection.close()
        tunnel.terminate()
        try:
            tunnel.wait(timeout=5)
        except subprocess.TimeoutExpired:
            tunnel.kill()
            tunnel.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if json.loads(aws("sts", "get-caller-identity"))["Account"] != "851725225123":
        raise RuntimeError("Unexpected AWS account")
    def secret(name):
        return json.loads(aws("secretsmanager", "get-secret-value", "--secret-id", name))
    api_version = secret("staging/dashboard/api")
    api = json.loads(api_version["SecretString"])
    reader = json.loads(secret("staging/dashboard/clickhouse")["SecretString"])["ANALYTICS_READER_PASSWORD"]
    field = "ANALYTICS_CLICKHOUSE_READER_PASSWORD"
    if field in api and api[field] != reader:
        raise RuntimeError("Existing read credential differs; refusing rotation")
    missing = field not in api
    if not args.execute:
        print(json.dumps({"environment": "staging", "api_read_credential_missing": missing,
                          "steps": ["additive serving schema", "read-only fact view", "serving quota grant", "copy existing reader credential"],
                          "changes_applied": False}))
        return
    mysql = ["sh", "-c", 'MYSQL_PWD="$MARIADB_ROOT_PASSWORD" mariadb --batch --skip-column-names -u root dashboard']
    gate = kube_exec("statefulset/report-db", mysql, "SELECT blocked FROM dashboard_report_privacy WHERE id=1;").strip()
    if gate != "0":
        raise RuntimeError("Privacy maintenance must finish before schema preparation")
    schema = (ROOT / "manifests/analytics-pilot/base/config/report-store.sql").read_text()
    grant = "\n".join([
        "GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_section_admission TO 'dashboard_runtime'@'%';",
        "GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_section_subscriptions TO 'dashboard_runtime'@'%';",
        "GRANT DELETE ON dashboard.dashboard_section_subscriptions TO 'dashboard_privacy'@'%';",
    ])
    kube_exec("statefulset/report-db", mysql, schema + "\n" + grant)
    sql = (ROOT / "manifests/analytics-pilot/base/config/analytics.sql").read_text()
    view = sql[sql.index("CREATE OR REPLACE VIEW analytics.dashboard_measurements"):]
    apply_view(view)
    if missing:
        api[field] = reader
        token = str(uuid.uuid4())
        stage = "dashboard-reads-" + token
        aws("secretsmanager", "put-secret-value", "--secret-id", "staging/dashboard/api",
            "--client-request-token", token, "--version-stages", stage,
            "--secret-string", "file:///dev/stdin", input=json.dumps(api))
        # Compare-and-swap AWSCURRENT: never overwrite a concurrent secret edit.
        aws("secretsmanager", "update-secret-version-stage", "--secret-id", "staging/dashboard/api",
            "--version-stage", "AWSCURRENT", "--move-to-version-id", token,
            "--remove-from-version-id", api_version["VersionId"])
        aws("secretsmanager", "update-secret-version-stage", "--secret-id", "staging/dashboard/api",
            "--version-stage", stage, "--remove-from-version-id", token)
    print(json.dumps({"environment": "staging", "schema_prepared": True, "api_read_credential_prepared": True,
                      "flags_changed": False, "private_values": "withheld"}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("Staging dashboard read preparation failed; inspect privately. No keys printed.") from None
