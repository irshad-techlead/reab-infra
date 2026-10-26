"""Render/run a bounded staging progress operator. Never reads secret contents."""
import argparse
import json
import re
import subprocess
from datetime import datetime, timezone

CONTEXT = "arn:aws:eks:eu-west-1:851725225123:cluster/reab"
NS = "staging"
IMAGE = re.compile(r"851725225123\.dkr\.ecr\.eu-west-1\.amazonaws\.com/reab-backend:staging-[a-f0-9]{40}$")


def k(*args):
    return subprocess.check_output(["kubectl", "--context", CONTEXT, *args], text=True)


def resource(ns, kind, name):
    return json.loads(k("-n", ns, "get", kind, name, "-o", "json"))


def manifest(deployment, command):
    template = deployment["spec"]["template"]["spec"]
    app = next(c for c in template["containers"] if c["name"] == "backend")
    image = app["image"]
    if not IMAGE.fullmatch(image):
        raise ValueError("A reviewed staging backend image is required")
    names = {e["name"]: e for e in app.get("env", [])}
    env = [{"name": name, "valueFrom": {"secretKeyRef": {
        "name": "backend-secrets", "key": name}}}
        for name in ["DB_HOST", "DB_PORT", "DB_USERNAME", "DB_PASSWORD", "DB_DATABASE", "REDIS_HOST", "QUEUE_PORT"]]
    for name in ["VIEW_MULTIPLIER_TIERS", "VIEW_BONUS_INITIAL_DELAY_SECONDS", "VIEW_BONUS_DRIP_RATE", "VIEW_BONUS_TICK_SECONDS", "VIEW_BONUS_REVEAL_SECONDS"]:
        env.append(names.get(name, {"name": name, "valueFrom": {"secretKeyRef": {
            "name": "backend-secrets", "key": name, "optional": True}}}))
    env += [{"name": name, "value": value} for name, value in {
        "DASHBOARD_PROCESS_ROLE": "progress-cutover", "ANALYTICS_ENVIRONMENT": "staging",
        "ANALYTICS_CA_FILE": "/etc/analytics-tls/ca.crt", "NODE_OPTIONS": "--max-old-space-size=128",
        "PROGRESS_BRIDGE_IMAGE": image}.items()]
    env.append({"name": "DASHBOARD_PROGRESS_OPERATOR_DB_URL", "valueFrom": {
        "secretKeyRef": {"name": "progress-cutover-credentials", "key": "DASHBOARD_PROGRESS_OPERATOR_DB_URL"}}})
    ca = next(v for v in template["volumes"] if v["name"] == "dashboard-ca")
    mount = next(v for v in app["volumeMounts"] if v["name"] == "dashboard-ca")
    name = "dashboard-progress-" + command + "-" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return {"apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": name, "namespace": NS},
        "spec": {"backoffLimit": 0, "activeDeadlineSeconds": 60, "ttlSecondsAfterFinished": 3600,
            "template": {"metadata": {"labels": {"app": "dashboard-progress-cutover"}}, "spec": {
                "restartPolicy": "Never", "automountServiceAccountToken": False,
                "securityContext": {"runAsNonRoot": True, "runAsUser": 1000, "seccompProfile": {"type": "RuntimeDefault"}},
                "containers": [{"name": "operator", "image": image,
                    "command": ["node", "dist/creator-dashboard/progress-cutover.main.js", command], "env": env,
                    "resources": {"requests": {"cpu": "50m", "memory": "64Mi"}, "limits": {"cpu": "250m", "memory": "256Mi"}},
                    "securityContext": {"readOnlyRootFilesystem": True, "allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}},
                    "volumeMounts": [mount, {"name": "tmp", "mountPath": "/tmp"}]}],
                "volumes": [ca, {"name": "tmp", "emptyDir": {"sizeLimit": "16Mi"}}]}}}}


def verify_runtime(deployment, command):
    app = next(c for c in deployment["spec"]["template"]["spec"]["containers"] if c["name"] == "backend")
    if command in ["initialize", "status"]:
        return
    expected = app["image"]
    expected_digest = None
    groups = [(NS, "backend"), ("dashboard-analytics-staging", "processor"), ("dashboard-analytics-staging", "collector"), ("dashboard-analytics-staging", "relay")]
    for namespace, role in groups:
        workload = resource(namespace, "deployment", role)
        desired = workload["spec"].get("replicas", 0)
        pods = json.loads(k("-n", namespace, "get", "pods", "-l", "app="+role, "-o", "json"))["items"]
        live = [p for p in pods if p["status"]["phase"] not in ["Succeeded", "Failed"]]
        if not desired or len(live) != desired:
            raise ValueError("Runtime rollout must finish before cutover: " + role)
        for pod in live:
            container = next(c for c in pod["spec"]["containers"] if c["name"] == role)
            status = next(c for c in pod["status"].get("containerStatuses", []) if c["name"] == role)
            digest = status.get("imageID", "").split("@")[-1]
            if role == "backend":
                if container["image"] != expected or not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
                    raise ValueError("Backend image digest is not verified")
                if expected_digest and digest != expected_digest:
                    raise ValueError("Backend replicas disagree on their image")
                expected_digest = digest
            if pod["metadata"].get("deletionTimestamp") or digest != expected_digest or not status.get("state", {}).get("running"):
                raise ValueError("Every API/collector/processor/relay must run the same reviewed image")
            if role != "collector" and not status.get("ready"):
                raise ValueError("Runtime is not ready: " + role)
            # A deliberately budget-paused collector may be unready. Its new
            # code/flag must still be running; no budget/privacy gate is bypassed.
            probe = "if(process.env.BYTE_PROGRESS_PIPELINE_ENABLED!=='true'||!require('fs').existsSync('dist/creator-dashboard/analytics/progress-ledger.js'))process.exit(1)"
            if role == "processor":
                probe += ";if(!process.env.DASHBOARD_STORE_DB_URL||new URL(process.env.DASHBOARD_STORE_DB_URL).username!=='dashboard_progress')process.exit(1)"
            if role == "relay":
                probe += ";if(!process.env.DASHBOARD_STORE_DB_URL||new URL(process.env.DASHBOARD_STORE_DB_URL).username!=='dashboard_progress_relay'||!process.env.ANALYTICS_TOS_ACCESS_KEY||!process.env.ANALYTICS_SQS_CORE_URL||!require('fs').existsSync('dist/creator-dashboard/analytics/progress-journal-relay.js'))process.exit(1)"
            k("-n", namespace, "exec", pod["metadata"]["name"], "-c", role, "--", "node", "-e", probe)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["initialize", "fence", "seed", "activate", "status"])
    parser.add_argument("--execute", action="store_true", help="Create the rendered Job after live runtime verification")
    args = parser.parse_args()
    deployment = resource(NS, "deployment", "backend")
    job = manifest(deployment, args.command)
    if args.execute:
        verify_runtime(deployment, args.command)
        result = subprocess.run(["kubectl", "--context", CONTEXT, "create", "-f", "-"], input=json.dumps(job), text=True, check=True, capture_output=True)
        print(result.stdout.strip())
        print("Inspect this Job's controlled status output before the next command; never flip authority flags manually.")
    else:
        print(json.dumps(job, indent=2))


if __name__ == "__main__":
    main()
