"""Render/run an environment-bound progress operator. Never reads secret contents."""
import argparse
import json
import re
import ipaddress
import subprocess
from datetime import datetime, timezone

CONTEXT = "arn:aws:eks:eu-west-1:851725225123:cluster/reab"
NS = "staging"
IMAGE = re.compile(r"851725225123\.dkr\.ecr\.eu-west-1\.amazonaws\.com/reab-backend:staging-[a-f0-9]{40}$")
PRODUCTION_IMAGE = re.compile(r"851725225123\.dkr\.ecr\.eu-west-1\.amazonaws\.com/reab-backend(?::main-[a-f0-9]{40})?@sha256:[a-f0-9]{64}$")


def k(*args):
    return subprocess.check_output(["kubectl", "--context", CONTEXT, *args], text=True)


def resource(ns, kind, name):
    return json.loads(k("-n", ns, "get", kind, name, "-o", "json"))


def prepare_production_network():
    host = "production.c78qaw6caikt.eu-west-1.rds.amazonaws.com"
    policy = resource("production", "networkpolicy", "progress-cutover-isolation")
    if (policy["metadata"].get("annotations", {}).get("analytics.reab.com/source-host") != host or
        policy["spec"].get("podSelector") != {"matchLabels": {"app": "dashboard-progress-cutover"}}):
        raise ValueError("Reviewed production operator isolation is required")
    probe = "require('dns').promises.lookup('" + host + "',{all:true}).then(r=>console.log(JSON.stringify(r.map(x=>x.address)))).catch(()=>process.exit(1))"
    addresses = json.loads(k("-n", "production", "exec", "deployment/backend", "-c", "backend", "--", "node", "-e", probe))
    if not addresses or len(addresses) > 8:
        raise ValueError("Bounded production source DNS is required")
    cidrs = []
    for address in sorted(set(addresses)):
        ip = ipaddress.ip_address(address)
        if ip.version != 4 or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            raise ValueError("Invalid production RDS address")
        cidrs.append({"ipBlock": {"cidr": str(ip) + "/32"}})
    # Keep the reviewed private service/DNS rules; replace only old /32 RDS rules.
    egress = [r for r in policy["spec"]["egress"] if not any("ipBlock" in peer for peer in r.get("to", []))]
    egress.append({"to": cidrs, "ports": [{"protocol": "TCP", "port": 3306}]})
    k("-n", "production", "patch", "networkpolicy", "progress-cutover-isolation", "--type=json", "-p",
      json.dumps([{"op": "replace", "path": "/spec/egress", "value": egress}]))


def manifest(deployment, command, environment="staging"):
    if environment not in ["staging", "production"]:
        raise ValueError("Explicit progress environment required")
    production = environment == "production"
    template = deployment["spec"]["template"]["spec"]
    app = next(c for c in template["containers"] if c["name"] == "backend")
    image = app["image"]
    if not (PRODUCTION_IMAGE if production else IMAGE).fullmatch(image):
        raise ValueError("A reviewed environment-bound backend image is required")
    names = {e["name"]: e for e in app.get("env", [])}
    env = [{"name": name, "valueFrom": {"secretKeyRef": {
        "name": "backend-secrets", "key": name}}}
        for name in ["DB_HOST", "DB_PORT", "DB_USERNAME", "DB_PASSWORD", "DB_DATABASE", "REDIS_HOST", "QUEUE_PORT"]]
    if production:
        env = [e for e in env if not e["name"].startswith("DB_")]
        env += [{"name": name, "value": value} for name, value in {
            "NODE_ENV": "production",
            "DB_HOST": "production.c78qaw6caikt.eu-west-1.rds.amazonaws.com", "DB_PORT": "3306", "DB_DATABASE": "flightcontrol",
            "DB_USERNAME": "dashboard_progress_cutover", "DASHBOARD_PRODUCTION_PROGRESS_CUTOVER_ENABLED": "true",
            "DASHBOARD_PROGRESS_SOURCE_CA_FILE": "/etc/rds-ca/rds-ca.pem"}.items()]
        env.append({"name": "DB_PASSWORD", "valueFrom": {"secretKeyRef": {"name": "progress-cutover-credentials", "key": "DASHBOARD_PROGRESS_CORE_PASSWORD"}}})
    for name in ["VIEW_MULTIPLIER_TIERS", "VIEW_BONUS_INITIAL_DELAY_SECONDS", "VIEW_BONUS_DRIP_RATE", "VIEW_BONUS_TICK_SECONDS", "VIEW_BONUS_REVEAL_SECONDS"]:
        env.append(names.get(name, {"name": name, "valueFrom": {"secretKeyRef": {
            "name": "backend-secrets", "key": name, "optional": True}}}))
    env += [{"name": name, "value": value} for name, value in {
        "DASHBOARD_PROCESS_ROLE": "progress-cutover", "ANALYTICS_ENVIRONMENT": environment,
        "NODE_OPTIONS": "--max-old-space-size=128",
        "PROGRESS_BRIDGE_IMAGE": image.split("@")[0].split(":main-")[0] + "@" + image.split("@")[1] if production else image}.items()]
    env.append({"name": "DASHBOARD_PROGRESS_OPERATOR_DB_URL", "valueFrom": {
        "secretKeyRef": {"name": "progress-cutover-credentials", "key": "DASHBOARD_PROGRESS_OPERATOR_DB_URL"}}})
    ca = next(v for v in template["volumes"] if v["name"] == "dashboard-ca")
    mount = next(v for v in app["volumeMounts"] if v["name"] == "dashboard-ca")
    env.append({"name": "ANALYTICS_CA_FILE", "value": mount["mountPath"] + "/ca.crt"})
    volumes = [ca, {"name": "tmp", "emptyDir": {"sizeLimit": "16Mi"}}]
    mounts = [mount, {"name": "tmp", "mountPath": "/tmp"}]
    if production:
        volumes.append({"name": "source-ca", "configMap": {"name": "dashboard-progress-source-ca"}})
        mounts.append({"name": "source-ca", "mountPath": "/etc/rds-ca", "readOnly": True})
    name = "dashboard-progress-" + command + "-" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return {"apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": name, "namespace": environment},
        "spec": {"backoffLimit": 0, "activeDeadlineSeconds": 60, "ttlSecondsAfterFinished": 3600,
            "template": {"metadata": {"labels": {"app": "dashboard-progress-cutover"}}, "spec": {
                "restartPolicy": "Never", "automountServiceAccountToken": False,
                "securityContext": {"runAsNonRoot": True, "runAsUser": 1000, "seccompProfile": {"type": "RuntimeDefault"}},
                "containers": [{"name": "operator", "image": image,
                    "command": ["node", "dist/creator-dashboard/progress-cutover.main.js", command], "env": env,
                    "resources": {"requests": {"cpu": "50m", "memory": "64Mi"}, "limits": {"cpu": "250m", "memory": "256Mi"}},
                    "securityContext": {"readOnlyRootFilesystem": True, "allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}},
                    "volumeMounts": mounts}], "volumes": volumes}}}}


def verify_runtime(deployment, command, environment="staging"):
    app = next(c for c in deployment["spec"]["template"]["spec"]["containers"] if c["name"] == "backend")
    if command in ["initialize", "status"]:
        return
    expected = app["image"]
    expected_digest = None
    groups = [(environment, "backend")] + [("dashboard-analytics-" + environment, role) for role in ["processor", "collector", "relay"]]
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
    parser.add_argument("--environment", choices=["staging", "production"], default="staging")
    parser.add_argument("--execute", action="store_true", help="Create the rendered Job after live runtime verification")
    args = parser.parse_args()
    deployment = resource(args.environment, "deployment", "backend")
    job = manifest(deployment, args.command, args.environment)
    if args.execute:
        if args.environment == "production":
            prepare_production_network()
        verify_runtime(deployment, args.command, args.environment)
        result = subprocess.run(["kubectl", "--context", CONTEXT, "create", "-f", "-"], input=json.dumps(job), text=True, check=True, capture_output=True)
        print(result.stdout.strip())
        print("Inspect this Job's controlled status output before the next command; never flip authority flags manually.")
    else:
        print(json.dumps(job, indent=2))


if __name__ == "__main__":
    main()
