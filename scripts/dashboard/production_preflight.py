"""Read-only production preparation audit. Never enables flags or reads secret values.

Local validation: exit 0. --live: exit 2 for missing prerequisites; 1 for an
invalid configuration or failed read. Passing inventory is not activation approval.
"""
import argparse
import datetime as dt
import json
from pathlib import Path
import re
import subprocess
import sys
import yaml

ROOT = Path(__file__).resolve().parents[2]
PREP = ROOT / "manifests/analytics-pilot/production-preparation"
ACCOUNT = "851725225123"
REGION = "eu-west-1"
NS = "dashboard-analytics-production"
TOPIC = f"arn:aws:sns:{REGION}:{ACCOUNT}:dashboard-production-alerts"
SECRETS = ["clickhouse", "report-db", "analytics-state", "collector", "processor", "worker", "relay", "api", "privacy"]
AUDIT_CODES = {
    "PREPARATION_MODE_REQUIRED", "PRODUCTION_SCOPE_REQUIRED", "BOUNDED_WEB_COHORT_REQUIRED",
    "EXPLICIT_COHORT_REQUIRED", "SHARED_BUDGET_REQUIRED", "WORKLOADS_MUST_REMAIN_OFF",
    "SCHEDULES_MUST_REMAIN_OFF", "NO_PUBLIC_ROUTE_OR_JOB_IN_PREPARATION", "RUNTIME_MUST_REMAIN_OFF",
    "PRODUCTION_SECRETS_ONLY", "PRODUCTION_NAMESPACE_REQUIRED", "PRODUCTION_ALERT_SCOPE_REQUIRED",
    "SEPARATE_PRODUCTION_TOPIC_REQUIRED", "PRODUCTION_API_SCOPE_REQUIRED", "API_MUST_REMAIN_OFF",
    "NO_STAGING_API_DEPENDENCY", "READ_ONLY_DEPENDENCY_FAILED", "READ_ONLY_DEPENDENCY_TIMEOUT_OR_FORMAT",
    "READ_ONLY_OPERATION_REQUIRED", "WRONG_AWS_ACCOUNT", "WRONG_KUBERNETES_CONTEXT", "PREPARATION_RENDER_FAILED",
}


class ReadFailure(Exception):
    def __init__(self, operation, code):
        self.operation = operation
        self.code = code


def require(condition, code):
    if not condition:
        raise ValueError(code)


def validate(plan, docs, api_docs):
    require(plan["version"] == 1 and plan["mode"] == "prepare-only", "PREPARATION_MODE_REQUIRED")
    require((plan["account"], plan["region"], plan["namespace"]) == (ACCOUNT, REGION, NS), "PRODUCTION_SCOPE_REQUIRED")
    cohort = plan["cohort"]
    require(cohort["platform"] == "web" and cohort["guest_collection"] is False
            and type(cohort["maximum_actors"]) is int and 1 <= cohort["maximum_actors"] <= 10
            and cohort["initial_hours"] == 24, "BOUNDED_WEB_COHORT_REQUIRED")
    for key in ["actor_ids", "creator_ids"]:
        ids = cohort[key]
        require(isinstance(ids, list) and len(ids) <= cohort["maximum_actors"]
                and all(type(v) is int and 0 < v < 2**53 for v in ids)
                and len(ids) == len(set(ids)), "EXPLICIT_COHORT_REQUIRED")
    require(plan["budget"] == {"combined_monthly_usd": 200, "stop_forecast_usd": 180,
            "maximum_analytics_nodes": 1, "production_renewal": "manual-dated-reconciliation"}, "SHARED_BUDGET_REQUIRED")
    workloads = [d for d in docs if d["kind"] in ("Deployment", "StatefulSet")]
    require(len(workloads) == 7 and all(d["spec"]["replicas"] == 0 for d in workloads), "WORKLOADS_MUST_REMAIN_OFF")
    require(all(d["spec"].get("suspend") is True for d in docs if d["kind"] == "CronJob"), "SCHEDULES_MUST_REMAIN_OFF")
    require(not any(d["kind"] in ("HTTPRoute", "ReferenceGrant", "Job") for d in docs), "NO_PUBLIC_ROUTE_OR_JOB_IN_PREPARATION")
    runtime = next(d["data"] for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "analytics-runtime")
    require(runtime["ANALYTICS_ENVIRONMENT"] == "production"
            and all(v == "false" for k, v in runtime.items() if k.endswith("_ENABLED"))
            and runtime["ANALYTICS_COLLECTION_ALLOWED_ACTORS"] == ""
            and runtime["DASHBOARD_REFRESH_ALLOWED_OWNERS"] == "", "RUNTIME_MUST_REMAIN_OFF")
    for d in docs:
        if d["kind"] == "ExternalSecret":
            require(all(x["extract"]["key"].startswith("production/dashboard/") for x in d["spec"]["dataFrom"]), "PRODUCTION_SECRETS_ONLY")
        if d["kind"] in ("Deployment", "StatefulSet"):
            require(d["metadata"]["namespace"] == NS, "PRODUCTION_NAMESPACE_REQUIRED")
    route = next(d for d in docs if d["kind"] == "AlertmanagerConfig")
    require(route["metadata"]["namespace"] == NS, "PRODUCTION_ALERT_SCOPE_REQUIRED")
    require(route["spec"]["receivers"][0]["snsConfigs"][0]["topicARN"] == TOPIC, "SEPARATE_PRODUCTION_TOPIC_REQUIRED")
    api = next(d for d in api_docs if d["kind"] == "Deployment")
    require(api["metadata"]["namespace"] == "production", "PRODUCTION_API_SCOPE_REQUIRED")
    env = {e["name"]: e["value"] for e in api["spec"]["template"]["spec"]["containers"][0]["env"]}
    require(all(v == "false" for k, v in env.items() if k.endswith("_ENABLED"))
            and env["ANALYTICS_COLLECTION_ALLOWED_ACTORS"] == ""
            and env["DASHBOARD_REFRESH_ALLOWED_OWNERS"] == "", "API_MUST_REMAIN_OFF")
    require("staging" not in json.dumps(api_docs), "NO_STAGING_API_DEPENDENCY")


def read_json(command, allow_empty=False):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=30)
        require(result.returncode == 0, "READ_ONLY_DEPENDENCY_FAILED")
        # AWS CLI prints no document for an empty SQS ListQueues result. Treat
        # it as an empty inventory, never as evidence that resources exist.
        return {} if allow_empty and not result.stdout.strip() else json.loads(result.stdout)
    except (subprocess.TimeoutExpired, json.JSONDecodeError):
        raise ValueError("READ_ONLY_DEPENDENCY_TIMEOUT_OR_FORMAT") from None


def aws(service, operation, *args):
    # Fixed read operations only, including in CI fault-injection tests.
    require((service, operation) in {
        ("sts", "get-caller-identity"), ("eks", "list-nodegroups"), ("sqs", "list-queues"),
        ("secretsmanager", "list-secrets"), ("secretsmanager", "describe-secret"),
        ("sns", "list-topics"), ("sns", "list-subscriptions-by-topic"),
        ("ec2", "describe-vpc-endpoints"),
    }, "READ_ONLY_OPERATION_REQUIRED")
    try:
        return read_json(["aws", service, operation, *args, "--region", REGION, "--output", "json", "--no-cli-pager",
                          "--cli-connect-timeout", "5", "--cli-read-timeout", "10"], allow_empty=True)
    except ValueError as error:
        # Operation comes from the fixed allowlist above, never a resource ARN,
        # URL, response body or provider error message.
        raise ReadFailure(service + "." + operation, str(error)) from None


def inventory():
    # Fence account before querying any environment resources.
    require(aws("sts", "get-caller-identity").get("Account") == ACCOUNT, "WRONG_AWS_ACCOUNT")
    context = subprocess.run(["kubectl", "config", "current-context"], capture_output=True, text=True, timeout=10)
    require(context.returncode == 0 and context.stdout.strip() == f"arn:aws:eks:{REGION}:{ACCOUNT}:cluster/reab", "WRONG_KUBERNETES_CONTEXT")
    groups = aws("eks", "list-nodegroups", "--cluster-name", "reab")["nodegroups"]
    queues = aws("sqs", "list-queues", "--queue-name-prefix", "dashboard-production").get("QueueUrls", [])
    secrets = aws("secretsmanager", "list-secrets", "--filters", "Key=name,Values=production/dashboard/").get("SecretList", [])
    current = []
    for name in [f"production/dashboard/{s}" for s in SECRETS]:
        if any(s["Name"] == name for s in secrets):
            metadata = aws("secretsmanager", "describe-secret", "--secret-id", name)
            if not metadata.get("DeletedDate") and any("AWSCURRENT" in stages for stages in metadata.get("VersionIdsToStages", {}).values()):
                current.append(name)
    topics = aws("sns", "list-topics").get("Topics", [])
    subscriptions = aws("sns", "list-subscriptions-by-topic", "--topic-arn", TOPIC).get("Subscriptions", []) if any(t["TopicArn"] == TOPIC for t in topics) else []
    confirmed = any(s.get("Protocol") == "email" and s.get("Endpoint") == "mhamzariaz07@gmail.com"
                    and str(s.get("SubscriptionArn", "")).startswith(f"arn:aws:sns:{REGION}:{ACCOUNT}:") for s in subscriptions)
    namespaces = read_json(["kubectl", "get", "namespaces", "--field-selector", f"metadata.name={NS}", "-o", "json"])
    endpoint = aws("ec2", "describe-vpc-endpoints", "--vpc-endpoint-ids", "vpce-05290b50143e3cdfb")["VpcEndpoints"]
    blockers = []
    if "dashboard-staging" in groups: blockers.append("STAGING_USES_SINGLE_NODE_BUDGET")
    if "dashboard-production" not in groups: blockers.append("PRODUCTION_NODE_ABSENT")
    expected_queues = {f"dashboard-production-{lane}{suffix}" for lane in ["client", "core"] for suffix in ["", "-dead"]}
    if not expected_queues.issubset({q.rsplit("/", 1)[-1] for q in queues}): blockers.append("PRODUCTION_QUEUES_ABSENT")
    if len(current) != len(SECRETS): blockers.append("PRODUCTION_SECRET_VERSIONS_INCOMPLETE")
    if not confirmed: blockers.append("PRODUCTION_EMAIL_SUBSCRIPTION_UNCONFIRMED")
    if not namespaces.get("items"): blockers.append("PRODUCTION_ANALYTICS_NAMESPACE_ABSENT")
    if not endpoint or endpoint[0].get("State") != "available": blockers.append("SHARED_SQS_ENDPOINT_UNAVAILABLE")
    return {"analytics_nodegroups": sorted(g for g in groups if g.startswith("dashboard-")),
            "production_queue_count": len(queues), "current_production_secret_count": len(current),
            "production_email_confirmed": confirmed, "blockers": blockers}


def budget_status(path, now=None):
    if path is None: return {"valid": False, "code": "FRESH_COMBINED_BUDGET_EVIDENCE_REQUIRED"}
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        require(path.stat().st_size <= 8388608, "BUDGET_INPUT_INVALID")
        row = json.loads(path.read_text())
        ms = int(now.timestamp() * 1000)
        integer = lambda n: type(n) is int
        money = lambda n: integer(n) and 0 <= n <= 200000000000
        require(set(row) == {"version", "environment", "month", "checked_ms", "expires_ms", "aws", "byteplus",
                            "tax_and_recovery_reserve_nanousd", "ledger_at_reconcile_nanousd"}, "BUDGET_INPUT_INVALID")
        require(type(row["version"]) is int and row["version"] == 1 and row["environment"] == "production"
                and row["month"] == now.strftime("%Y-%m")
                and integer(row["checked_ms"]) and 0 <= ms - row["checked_ms"] <= 86400000
                and integer(row["expires_ms"]) and ms + 10000 < row["expires_ms"] <= row["checked_ms"] + 86400000,
                "BUDGET_STALE_OR_WRONG_ENVIRONMENT")
        for p in [row["aws"], row["byteplus"]]:
            require(set(p) == {"observed_ms", "forecast_nanousd", "evidence_sha256"}
                    and money(p["forecast_nanousd"]) and re.fullmatch(r"[a-f0-9]{64}", p["evidence_sha256"])
                    and integer(p["observed_ms"]) and 0 <= row["checked_ms"] - p["observed_ms"] <= 259200000, "BUDGET_PROVIDER_EVIDENCE_INVALID")
        reserve = row["tax_and_recovery_reserve_nanousd"]
        require(money(reserve) and money(row["ledger_at_reconcile_nanousd"]), "BUDGET_INPUT_INVALID")
        total = row["aws"]["forecast_nanousd"] + row["byteplus"]["forecast_nanousd"] + reserve
        require(total < 180000000000, "COMBINED_BUDGET_EXCEEDS_ADMISSION_GATE")
        return {"valid": True, "forecast_plus_reserve_usd": total / 1e9,
                "note": "Evidence must cover staging overlap, production, shared endpoint, backups and BytePlus; backend validates again before publishing."}
    except (KeyError, TypeError, ValueError, OSError):
        return {"valid": False, "code": "BUDGET_EVIDENCE_INVALID_STALE_OR_OVER_GATE"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--budget-evidence", type=Path)
    args = parser.parse_args()
    configuration_valid = False
    try:
        plan = json.loads((PREP / "release.json").read_text())
        rendered = subprocess.run(["kubectl", "kustomize", str(PREP)], capture_output=True, text=True, timeout=30)
        require(rendered.returncode == 0, "PREPARATION_RENDER_FAILED")
        api_docs = list(yaml.safe_load_all((ROOT / "manifests/analytics-pilot/routing/core-api-production.yaml.example").read_text()))
        validate(plan, list(yaml.safe_load_all(rendered.stdout)), api_docs)
        configuration_valid = True
        budget = budget_status(args.budget_evidence)
        report = {"configuration_valid": True, "activation_ready": False,
                  "budget": budget, "remaining_activation_gates": plan["activation_gates"]}
        if args.live:
            report["live_inventory"] = inventory()
        print(json.dumps(report, indent=2))
        return 2 if args.live and (report["live_inventory"]["blockers"] or not budget["valid"]) else 0
    except Exception as error:
        # Only our own fixed codes; dependency messages/bodies are not printed.
        code = str(error) if isinstance(error, ValueError) and str(error) in AUDIT_CODES else "PREPARATION_AUDIT_FAILED"
        record = {"configuration_valid": configuration_valid, "activation_ready": False, "error_code": code}
        if isinstance(error, ReadFailure):
            record.update(error_code=error.code if error.code in AUDIT_CODES else "PREPARATION_AUDIT_FAILED", operation=error.operation)
        print(json.dumps(record))
        return 1


if __name__ == "__main__":
    sys.exit(main())
