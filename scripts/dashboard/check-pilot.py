"""Validate deployment safeguards; never apply resources or read secret values."""

import argparse, json, subprocess
import re
from pathlib import Path
import yaml

parser = argparse.ArgumentParser()
parser.add_argument("environment", choices=["staging", "production"])
parser.add_argument("--storage-profile", choices=["default", "production34"], default="default")
parser.add_argument(
    "--activation",
    action="store_true",
    help="Reject placeholders and require immutable application images",
)
parser.add_argument(
    "--live",
    action="store_true",
    help="Read existing policy-agent and secret readiness only",
)
parser.add_argument(
    "--backend", type=Path, help="Compare the separately reviewed backend SQL files"
)
parser.add_argument(
    "--overlay",
    type=Path,
    help="Explicit reviewed activation overlay; defaults still validate the disabled environment",
)
args = parser.parse_args()
if args.storage_profile == "production34":
    assert args.environment == "production" and args.activation and args.overlay, "Bounded production profile requires an explicit activation overlay"
root = Path(__file__).resolve().parents[2]
text = subprocess.check_output(
    [
        "kubectl",
        "kustomize",
        str(args.overlay or (root / "manifests/analytics-pilot" / args.environment)),
    ],
    text=True,
)
docs = list(yaml.safe_load_all(text))
namespace = f"dashboard-analytics-{args.environment}"
# Operator-generated namespace routes continue to sibling global routes. Keep
# staging SNS alerts out of production Slack notification routes.
monitoring = yaml.safe_load(
    (root / "manifests/core/monitoring/prometheus/helm-release.yaml").read_text()
)
alert_routes = monitoring["spec"]["values"]["alertmanager"]["config"]["route"]["routes"]
for route in alert_routes:
    if route.get("receiver") == "slack-notifications":
        assert 'namespace!="dashboard-analytics-staging"' in route.get(
            "matchers", []
        ), "Staging SNS alerts must not fall through to Slack"
        assert 'namespace!="dashboard-analytics-production"' in route.get("matchers", []), "Production SNS alerts must not fall through to Slack"
workloads = [d for d in docs if d["kind"] in ["Deployment", "StatefulSet"]]
assert len(workloads) == 7, "Expected three databases and four bounded processes"
sql_container = next(w for w in workloads if w["metadata"]["name"] == "report-db")[
    "spec"
]["template"]["spec"]["containers"][0]
assert (
    "command" not in sql_container and sql_container["args"][0] == "mariadbd"
), "Preserve MariaDB's official initialization entrypoint"
for item in workloads:
    assert item["metadata"]["namespace"] == namespace
    if not args.activation:
        assert item["spec"]["replicas"] == 0, "Default workloads must remain disabled"
    assert (
        item["spec"].get("replicas", 1) <= 1
    ), "Pilot workloads cannot scale out automatically"
    pod = item["spec"]["template"]["spec"]
    assert not pod.get("hostNetwork") and not pod.get("hostPID")
    assert all("hostPath" not in v for v in pod.get("volumes", []))
    for c in pod["containers"]:
        assert c["securityContext"].get("allowPrivilegeEscalation") is False
        assert c["securityContext"].get("runAsNonRoot") is True
        assert c["securityContext"].get("capabilities", {}).get("drop") == ["ALL"]
        if args.activation:
            assert (
                "@sha256:" in c["image"] and "REVIEW-REQUIRED" not in c["image"]
            ), "Pin reviewed immutable images"
    if args.environment == "staging":
        host = pod["nodeSelector"].get("kubernetes.io/hostname", "")
        dedicated = (
            pod["nodeSelector"].get("workload") == "dashboard-analytics"
            and pod["nodeSelector"].get("analytics-environment") == "staging"
        )
        assert host or (
            args.activation and dedicated
        ), "Staging must select verified compute explicitly"
        if args.activation and host:
            assert "REPLACE_" not in host, "Verify and select staging capacity first"
    else:
        assert pod["nodeSelector"]["workload"] == "dashboard-analytics"
expanded = [d for d in docs if d["kind"] == "PersistentVolumeClaim"]
if expanded:
    assert args.environment == "staging" and args.activation
    assert len(expanded) == 1
    claim = expanded[0]
    assert claim["metadata"]["name"] == "data-report-db-0"
    assert claim["spec"]["storageClassName"] == "analytics-gp3-staging"
    assert claim["spec"]["resources"]["requests"]["storage"] == "8Gi"
    assert claim["metadata"]["annotations"]["kustomize.toolkit.fluxcd.io/prune"] == "disabled"
sizes = [
    int(
        w["spec"]["volumeClaimTemplates"][0]["spec"]["resources"]["requests"][
            "storage"
        ].removesuffix("Gi")
    )
    for w in workloads
    if w["kind"] == "StatefulSet"
]
assert sum(sizes) + (6 if expanded else 0) == (
    34 if args.storage_profile == "production34" else 120 if args.environment == "production" else 13 if expanded else 7
), "Unexpected data-storage cost"
classes = [d for d in docs if d["kind"] == "StorageClass"]
assert (
    len(classes) == 1
    and classes[0]["parameters"]["encrypted"] == "true"
    and classes[0]["allowVolumeExpansion"] is bool(expanded)
)
assert classes[0]["volumeBindingMode"] == "WaitForFirstConsumer"
assert all(
    d["spec"].get("type", "ClusterIP") == "ClusterIP"
    for d in docs
    if d["kind"] == "Service"
)
for d in docs:
    if d["kind"] == "ConfigMap" and d["metadata"]["name"].startswith(
        "analytics-runtime"
    ):
        assert d["data"]["DASHBOARD_REPORT_PROVIDER"] == "clickhouse"
        assert "DASHBOARD_SOURCE_DB_URL" not in d["data"]
        if not args.activation:
            assert all(
                v == "false" for k, v in d["data"].items() if k.endswith("_ENABLED")
            )
    if d["kind"] == "CronJob":
        if not args.activation:
            assert d["spec"]["suspend"] is True
        else:
            backup_pod = d["spec"]["jobTemplate"]["spec"]["template"]["spec"]
            assert (
                "@sha256:" in backup_pod["containers"][0]["image"]
            ), "Pin the operations image"
            assert "REPLACE_" not in str(
                backup_pod["nodeSelector"]
            ), "Verify backup scheduling separately from database scheduling"
# Recovery is independent of the killed backup and has no AWS identity.
refresh = next(
    d
    for d in docs
    if d["kind"] == "CronJob" and d["metadata"]["name"] == "dashboard-report-refresh"
)
if not args.activation:
    assert refresh["spec"]["suspend"] is True
if not refresh["spec"].get("suspend", False):
    refresh_config = next(
        d["data"]
        for d in docs
        if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "analytics-runtime"
    )
    assert refresh_config["DASHBOARD_AUTOMATIC_REFRESH_ENABLED"] == "true"
    assert refresh_config["ANALYTICS_MEASUREMENT_REDUCER_ENABLED"] == "true"
    owners = refresh_config["DASHBOARD_REFRESH_ALLOWED_OWNERS"].split(",")
    assert 1 <= len(owners) <= 100 and all(
        re.fullmatch(r"[1-9][0-9]*", x.strip()) and int(x) <= 9007199254740991
        for x in owners
    )
runtime_scope = next(d["data"] for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "analytics-runtime")
if runtime_scope.get("DASHBOARD_PRODUCTION_ALL_ACCOUNTS_ENABLED") == "true":
    assert args.environment == "production" and runtime_scope["ANALYTICS_ENVIRONMENT"] == "production"
    assert runtime_scope.get("DASHBOARD_STAGING_ALL_ACCOUNTS_ENABLED") == "false"
if runtime_scope.get("DASHBOARD_STAGING_ALL_ACCOUNTS_ENABLED") == "true":
    assert args.environment == "staging" and runtime_scope["ANALYTICS_ENVIRONMENT"] == "staging", "All-account admission is staging-only"
assert refresh["spec"]["concurrencyPolicy"] == "Forbid"
refresh_job = refresh["spec"]["jobTemplate"]["spec"]
assert refresh_job["backoffLimit"] == 0 and refresh_job["activeDeadlineSeconds"] == 120
refresh_pod = refresh_job["template"]["spec"]
assert refresh_pod["serviceAccountName"] == "worker"
refresh_container = refresh_pod["containers"][0]
assert refresh_container["command"][-1] == "refresh-projections"
assert refresh_container["envFrom"] == [{"configMapRef": {"name": "analytics-runtime"}}]
refresh_env = {e["name"]: e for e in refresh_container["env"]}
assert refresh_env["DASHBOARD_PROCESS_ROLE"]["value"] == "maintenance"
assert refresh_env["ANALYTICS_CLICKHOUSE_READER"]["value"] == "publisher"
assert refresh_env["ANALYTICS_CLICKHOUSE_WRITER"]["value"] == "publisher"
assert refresh_env["DASHBOARD_STORE_DB_URL"]["valueFrom"]["secretKeyRef"] == {
    "name": "worker-credentials",
    "key": "DASHBOARD_STORE_DB_URL",
}
assert not any(
    k in refresh_env
    for k in [
        "DB_HOST",
        "DB_USERNAME",
        "DB_PASSWORD",
        "DASHBOARD_SOURCE_DB_URL",
        "AWS_ACCESS_KEY_ID",
        "TOS_ACCESS_KEY",
    ]
)
for key in [
    "ANALYTICS_CLICKHOUSE_READER_PASSWORD",
    "ANALYTICS_CLICKHOUSE_WRITER_PASSWORD",
]:
    assert refresh_env[key]["valueFrom"]["secretKeyRef"] == {
        "name": "clickhouse-credentials",
        "key": "ANALYTICS_PUBLISHER_PASSWORD",
    }
refresh_secret_refs = [
    e["valueFrom"]["secretKeyRef"]
    for e in refresh_env.values()
    if "secretKeyRef" in e.get("valueFrom", {})
]
retention = next(
    d
    for d in docs
    if d["kind"] == "CronJob" and d["metadata"]["name"] == "dashboard-archive-retention"
)
if not args.activation:
    assert retention["spec"]["suspend"] is True
assert retention["spec"]["concurrencyPolicy"] == "Forbid"
retention_job = retention["spec"]["jobTemplate"]["spec"]
assert (
    retention_job["backoffLimit"] == 0 and retention_job["activeDeadlineSeconds"] == 120
)
retention_pod = retention_job["template"]["spec"]
assert retention_pod["serviceAccountName"] == "worker"
retention_container = retention_pod["containers"][0]
assert retention_container["command"][-1] == "expire-archives"
assert retention_container["envFrom"] == [
    {"configMapRef": {"name": "analytics-runtime"}}
]
retention_env = {e["name"]: e for e in retention_container["env"]}
assert retention_env["ANALYTICS_PRIVACY_MAINTENANCE_ENABLED"]["value"] == "true"
for target, source in [
    ("DASHBOARD_STORE_DB_URL", "DASHBOARD_RETENTION_DB_URL"),
    ("ANALYTICS_TOS_ACCESS_KEY", "ANALYTICS_RETENTION_TOS_ACCESS_KEY"),
    ("ANALYTICS_TOS_SECRET_KEY", "ANALYTICS_RETENTION_TOS_SECRET_KEY"),
]:
    assert retention_env[target]["valueFrom"]["secretKeyRef"] == {
        "name": "privacy-credentials",
        "key": source,
    }
assert not any(
    k in retention_env
    for k in [
        "ANALYTICS_REDIS_URL",
        "ANALYTICS_CLICKHOUSE_READER_PASSWORD",
        "ANALYTICS_CLICKHOUSE_WRITER_PASSWORD",
        "DB_HOST",
        "AWS_ACCESS_KEY_ID",
        "ANALYTICS_BUDGET_REDIS_URL",
    ]
)
refresh_secret_refs += [
    e["valueFrom"]["secretKeyRef"]
    for e in retention_env.values()
    if "secretKeyRef" in e.get("valueFrom", {})
]
declared_secret_names = {
    d["spec"].get("target", {}).get("name", d["metadata"]["name"])
    for d in docs
    if d["kind"] == "ExternalSecret"
}
assert all(
    ref["name"] in declared_secret_names for ref in refresh_secret_refs
), "Refresh credentials must reference a declared ExternalSecret target"
assert refresh_container["securityContext"]["readOnlyRootFilesystem"] is True
assert refresh_container["securityContext"]["allowPrivilegeEscalation"] is False
assert refresh_container["securityContext"]["capabilities"]["drop"] == ["ALL"]
refresh_sa = next(
    d
    for d in docs
    if d["kind"] == "ServiceAccount" and d["metadata"]["name"] == "worker"
)
assert refresh_sa["automountServiceAccountToken"] is False
assert "eks.amazonaws.com/role-arn" not in refresh_sa["metadata"].get("annotations", {})


# Include one simultaneous run of every Forbid CronJob. A scheduler that fits
# only while backups are idle is not a valid full pilot resource budget.
def quantity(value, unit):
    if unit == "cpu":
        return float(value[:-1]) if value.endswith("m") else float(value) * 1000
    if value.endswith("Gi"):
        return float(value[:-2]) * 1024
    return float(value[:-2])


pods = [w["spec"]["template"]["spec"] for w in workloads] + [
    d["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    for d in docs
    if d["kind"] == "CronJob"
]
quota = next(d["spec"]["hard"] for d in docs if d["kind"] == "ResourceQuota")
assert len(pods) <= int(
    quota["pods"]
), "Full pilot including concurrent jobs exceeds pod quota"
for budget in ["requests", "limits"]:
    for unit in ["cpu", "memory"]:
        total = sum(
            quantity(c["resources"][budget][unit], unit)
            for pod in pods
            for c in pod["containers"]
        )
        assert total <= quantity(
            quota[f"{budget}.{unit}"], unit
        ), f"Full pilot {budget}.{unit} exceeds its existing quota"
recovery = next(
    d
    for d in docs
    if d["kind"] == "CronJob" and d["metadata"]["name"] == "analytics-backup-recovery"
)
recovery_pod = recovery["spec"]["jobTemplate"]["spec"]["template"]["spec"]
assert recovery_pod["serviceAccountName"] == "backup-recovery"
assert recovery_pod["containers"][0]["args"][-1] == "--recover"
backup_cron = next(d for d in docs if d["kind"] == "CronJob" and d["metadata"]["name"] == "analytics-backup")
assert backup_cron["spec"]["jobTemplate"]["spec"]["template"]["metadata"]["labels"]["app"] == "backup"
assert recovery["spec"]["jobTemplate"]["spec"]["template"]["metadata"]["labels"]["app"] == "backup-recovery"
recovery_sa = next(
    d
    for d in docs
    if d["kind"] == "ServiceAccount" and d["metadata"]["name"] == "backup-recovery"
)
assert "eks.amazonaws.com/role-arn" not in recovery_sa["metadata"].get(
    "annotations", {}
)
journal = next(
    d
    for d in docs
    if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "analytics-backup-state"
)
assert not journal.get("data"), "Rendering must not reset a pending operational journal"
if args.backend:
    for name in ["analytics.sql", "report-store.sql", "privacy-runtime-grants.sql", "report-collection-grants.sql"]:
        assert (root / "manifests/analytics-pilot/base/config" / name).read_bytes() == (
            args.backend / "scripts/dashboard" / name
        ).read_bytes(), f"{name} differs from backend"
assert (root / "scripts/dashboard/snapshot-backup.py").read_bytes() == (
    root / "manifests/analytics-pilot/base/config/snapshot-backup.py"
).read_bytes()
if args.live:
    if args.activation:
        # A cached staging image can hide a digest removed by ECR's untagged
        # lifecycle policy. Validate pull availability before using a fresh node.
        account = subprocess.check_output(["aws", "sts", "get-caller-identity", "--query", "Account", "--output", "text"], text=True).strip()
        assert account == "851725225123", "Verify the deployment AWS account"
        images = {c["image"] for pod in pods for c in pod["containers"]}
        for pinned in sorted(images):
            match = re.fullmatch(r"851725225123\.dkr\.ecr\.eu-west-1\.amazonaws\.com/([a-z0-9._/-]+)@(sha256:[a-f0-9]{64})", pinned)
            if not match:
                continue  # The three database images use pinned vendor registries.
            result = subprocess.run(["aws", "ecr", "describe-images", "--region", "eu-west-1", "--registry-id", account,
                "--repository-name", match[1], "--image-ids", "imageDigest=" + match[2], "--output", "json"], capture_output=True, text=True, timeout=30)
            assert result.returncode == 0, "A pinned runtime image is no longer available in ECR"
            details = json.loads(result.stdout)["imageDetails"]
            assert len(details) == 1 and details[0]["imageDigest"] == match[2]
            if args.environment == "production":
                assert any(tag.startswith(("main-", "production-")) for tag in details[0].get("imageTags", [])), "Production images need a tag retained by the reviewed ECR lifecycle policy"
    cni = json.loads(
        subprocess.check_output(
            [
                "kubectl",
                "-n",
                "kube-system",
                "get",
                "daemonset",
                "aws-node",
                "-o",
                "json",
            ]
        )
    )
    agent = next(
        (
            c
            for c in cni["spec"]["template"]["spec"]["containers"]
            if c["name"] == "aws-eks-nodeagent"
        ),
        {},
    )
    assert "--enable-network-policy=true" in agent.get(
        "args", []
    ), "Network-policy agent is installed but enforcement is disabled; activation is blocked"
    controller = json.loads(
        subprocess.check_output(
            [
                "kubectl",
                "-n",
                "kube-system",
                "get",
                "configmap",
                "amazon-vpc-cni",
                "-o",
                "json",
            ]
        )
    )
    assert (
        controller.get("data", {}).get("enable-network-policy-controller") == "true"
    ), "Network-policy controller must be enabled"
    if args.activation:
        endpoints = json.loads(
            subprocess.check_output(
                [
                    "kubectl",
                    "-n",
                    namespace,
                    "get",
                    "policyendpoints.networking.k8s.aws",
                    "-o",
                    "json",
                ]
            )
        )
        assert endpoints.get(
            "items"
        ), "PolicyEndpoint rules must exist before activation; run actual allow/deny probes as well"
        secrets = json.loads(
            subprocess.check_output(
                ["kubectl", "-n", namespace, "get", "externalsecrets", "-o", "json"]
            )
        )["items"]
        by_target = {
            s["spec"].get("target", {}).get("name", s["metadata"]["name"]): s
            for s in secrets
        }
        assert declared_secret_names <= by_target.keys() and all(
            any(
                c["type"] == "Ready" and c["status"] == "True"
                for c in by_target[name].get("status", {}).get("conditions", [])
            )
            for name in declared_secret_names
        ), "Populate and verify every scoped workload secret declared by this overlay"
        for name in sorted({ref["name"] for ref in refresh_secret_refs}):
            # Ask Kubernetes to return key names only; credential values never
            # enter this process, diagnostic output or saved preflight artifacts.
            available_keys = set(
                subprocess.check_output(
                    [
                        "kubectl",
                        "-n",
                        namespace,
                        "get",
                        "secret",
                        name,
                        "-o",
                        'go-template={{range $key, $value := .data}}{{$key}}{{"\\n"}}{{end}}',
                    ],
                    text=True,
                ).splitlines()
            )
            required_keys = {
                ref["key"] for ref in refresh_secret_refs if ref["name"] == name
            }
            assert (
                required_keys <= available_keys
            ), f"Missing refresh credential keys in {name}"
print(
    f"{args.environment}: static safeguards passed; data={sum(sizes) + (6 if expanded else 0)} GiB; no changes applied"
)
print(
    "Runtime IAM, deny probes, restore/erasure, capacity, instrumentation and billing checks remain separate release gates."
)
