"""Prepare environment-bound progress schema and scoped credentials; preview by default.

Reuses existing Secrets Manager records, preserves their other fields, and never
changes authority or enables progress. Secret values travel only through stdin.
"""
import argparse
import json
from pathlib import Path
import re
import secrets
import subprocess
from urllib.parse import urlsplit
import uuid

ROOT = Path(__file__).resolve().parents[2]
CONTEXT = "arn:aws:eks:eu-west-1:851725225123:cluster/reab"
HOST = "report-db.dashboard-analytics-staging.svc.cluster.local"
PASSWORD = re.compile(r"[A-Za-z0-9_-]{32,128}\Z")


def aws(*args, input=None):
    return subprocess.check_output(["aws", *args, "--region", "eu-west-1"],
        input=input, text=True, stderr=subprocess.DEVNULL)


def kube(namespace, workload, command, payload):
    return subprocess.check_output(["kubectl", "--context", CONTEXT, "-n", namespace,
        "exec", "-i", workload, "--", *command], input=payload, text=True,
        stderr=subprocess.DEVNULL)


def credential(existing, field, user, password, environment="staging"):
    if not PASSWORD.fullmatch(password):
        raise RuntimeError("Dedicated base64url password required")
    host = f"report-db.dashboard-analytics-{environment}.svc.cluster.local"
    expected = f"mysql://{user}:{password}@{host}:3306/dashboard"
    if field in existing and existing[field] != expected:
        raise RuntimeError("Existing progress credential differs; refusing rotation")
    parsed = urlsplit(expected)
    if parsed.hostname != host or parsed.username != user:
        raise RuntimeError("Isolated progress credential required")
    existing[field] = expected


def save(name, version, payload):
    if payload == json.loads(version["SecretString"]):
        return
    token = str(uuid.uuid4())
    stage = "progress-prepare-" + token
    aws("secretsmanager", "put-secret-value", "--secret-id", name,
        "--client-request-token", token, "--version-stages", stage,
        "--secret-string", "file:///dev/stdin", input=json.dumps(payload))
    aws("secretsmanager", "update-secret-version-stage", "--secret-id", name,
        "--version-stage", "AWSCURRENT", "--move-to-version-id", token,
        "--remove-from-version-id", version["VersionId"])
    aws("secretsmanager", "update-secret-version-stage", "--secret-id", name,
        "--version-stage", stage, "--remove-from-version-id", token)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--environment", choices=["staging", "production"], default="staging")
    parser.add_argument("--relay-only", action="store_true", help="Add only the relay identity after a verified pipeline cutover")
    args = parser.parse_args()
    environment = args.environment
    if json.loads(aws("sts", "get-caller-identity"))["Account"] != "851725225123":
        raise RuntimeError("Unexpected AWS account")
    versions = {name: json.loads(aws("secretsmanager", "get-secret-value", "--secret-id", environment+"/dashboard/"+name))
        for name in ["report-db", "processor", "relay"]}
    values = {name: json.loads(v["SecretString"]) for name, v in versions.items()}
    database = values["report-db"]
    runtime = operator = None
    if not args.relay_only:
        runtime = database.setdefault("DASHBOARD_PROGRESS_DB_PASSWORD", secrets.token_urlsafe(48))
        operator = database.setdefault("DASHBOARD_PROGRESS_OPERATOR_DB_PASSWORD", secrets.token_urlsafe(48))
        credential(values["processor"], "DASHBOARD_PROGRESS_DB_URL", "dashboard_progress", runtime, environment)
        credential(database, "DASHBOARD_PROGRESS_OPERATOR_DB_URL", "dashboard_progress_operator", operator, environment)
    publisher = database.setdefault("DASHBOARD_PROGRESS_RELAY_DB_PASSWORD", secrets.token_urlsafe(48))
    credential(values["relay"], "DASHBOARD_PROGRESS_RELAY_DB_URL", "dashboard_progress_relay", publisher, environment)
    if not args.execute:
        print(json.dumps({"environment": environment, "changes_applied": False,
            "steps": ["additive isolated schema", "scoped TLS database identities", "existing secret records only"],
            "flags_changed": False}))
        return
    probe = """const {DataSource}=require('typeorm');
const d=new DataSource({type:'mysql',host:process.env.DB_HOST,port:Number(process.env.DB_PORT),username:process.env.DB_USERNAME,password:process.env.DB_PASSWORD,database:process.env.DB_DATABASE,entities:[],synchronize:false,logging:false});
(async()=>{if(process.env.BYTE_PROGRESS_PIPELINE_ENABLED==='true')throw 0;try{await d.initialize();const [r]=await d.query('SELECT mode FROM byte_progress_authority WHERE id=1');if(r?.mode!=='legacy')throw 0;console.log('legacy');}finally{if(d.isInitialized)await d.destroy()}})().catch(()=>process.exit(1));"""
    expected = "legacy"
    if environment == "production":
        ca = (ROOT / "manifests/analytics-pilot/base/config/rds-ca.pem").read_text()
        probe = probe.replace("entities:[],synchronize:false", "ssl:{ca:" + json.dumps(ca) + ",rejectUnauthorized:true,verifyIdentity:true},entities:[],synchronize:false")
    if args.relay_only:
        expected = "pipeline"
        probe = probe.replace("process.env.BYTE_PROGRESS_PIPELINE_ENABLED==='true'", "process.env.BYTE_PROGRESS_PIPELINE_ENABLED!=='true'")
        probe = probe.replace("if(r?.mode!=='legacy')throw 0;console.log('legacy');", "const {DashboardConnections}=require('./dist/creator-dashboard/reports/report-connections');const c=new DashboardConnections();try{const store=await c.store();const [p]=await store.query('SELECT mode,epoch FROM dashboard_progress_control WHERE id=1');if(r?.mode!=='pipeline'||p?.mode!=='pipeline'||p.epoch!==r.epoch)throw 0;console.log('pipeline');}finally{await c.onModuleDestroy()}")
        probe = probe.replace('SELECT mode FROM byte_progress_authority', 'SELECT mode,epoch FROM byte_progress_authority')
    if kube(environment, "deployment/backend", ["node", "-e", probe], "").strip() != expected:
        raise RuntimeError("Verified progress authority is required")
    mysql = ["sh", "-c", 'MYSQL_PWD="$MARIADB_ROOT_PASSWORD" mariadb --batch --skip-column-names -u root dashboard']
    if kube("dashboard-analytics-"+environment, "statefulset/report-db", mysql,
            "SELECT blocked FROM dashboard_report_privacy WHERE id=1;").strip() != "0":
        raise RuntimeError("Privacy maintenance must finish before preparation")
    # Save generated passwords first. Partial failures resume using these same
    # values; an existing SQL identity is never silently rotated.
    for name in ["report-db", "processor", "relay"]:
        save(environment+"/dashboard/"+name, versions[name], values[name])
    config = ROOT / "manifests/analytics-pilot/base/config"
    sql = "" if args.relay_only else (config / "report-store.sql").read_text() + "\n"
    identities = [("dashboard_progress_relay", publisher)] if args.relay_only else [("dashboard_progress", runtime), ("dashboard_progress_operator", operator), ("dashboard_progress_relay", publisher)]
    for user, password in identities:
        sql += f"CREATE USER IF NOT EXISTS '{user}'@'%' IDENTIFIED BY '{password}' REQUIRE SSL;\n"
    if args.relay_only:
        grants = [line for line in (config / "progress-runtime-grants.sql").read_text().splitlines() if line.startswith("GRANT ") and "TO 'dashboard_progress_relay'@'%';" in line]
        if len(grants) != 5:
            raise RuntimeError("Exact relay grants are required")
        sql += "REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'dashboard_progress_relay'@'%';\n" + "\n".join(grants)
    else:
        for name in ["progress-runtime-grants.sql", "report-collection-grants.sql", "privacy-runtime-grants.sql"]:
            sql += (config / name).read_text() + "\n"
    kube("dashboard-analytics-"+environment, "statefulset/report-db", mysql, sql)
    print(json.dumps({"environment": environment, "schema_prepared": True,
        "scoped_credentials_prepared": True, "flags_changed": False, "private_values": "withheld"}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("Progress preparation failed; no credentials printed. Authority was not changed.") from None
