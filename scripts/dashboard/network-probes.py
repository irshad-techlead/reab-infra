"""Owned staging Jobs proving network boundaries. No secrets or business writes.

Preview by default; --execute creates/deletes only uniquely named probe Jobs.
Requires the immutable backend image and approved CNI enforcement first.
"""

import argparse
import json
import re
import subprocess
import time

parser = argparse.ArgumentParser()
parser.add_argument("--image", required=True)
parser.add_argument("--execute", action="store_true")
args = parser.parse_args()
if not re.fullmatch(
    r"851725225123\.dkr\.ecr\.eu-west-1\.amazonaws\.com/reab-backend@sha256:[a-f0-9]{64}",
    args.image,
):
    raise ValueError("Use the reviewed immutable backend image")

NS = "dashboard-analytics-staging"
prefix = "dashboard-netcheck-" + str(int(time.time()))
created = []


def kube(*cmd, input=None):
    return subprocess.check_output(["kubectl", *cmd], input=input, text=True)


probe_js = r"""
const net = require('node:net');
async function probe(host,port,allow) {
 await require('node:dns').promises.lookup(host);
 const connected = await new Promise(resolve=> {
  const socket=net.createConnection({host,port});
  let finished=false;
  const done=value=>{if(!finished){finished=true;socket.destroy();resolve(value);}};
  socket.once('connect',()=>done(true));
  socket.once('error',()=>done(false));socket.setTimeout(3000,()=>done(false));
 });
 console.log(JSON.stringify({host,port,expected:allow?'allow':'deny',connected,pass:connected===allow}));
 if(connected!==allow) throw Error('Unexpected network access');
}
"""


def job(namespace, suffix, code, dedicated=False, labels=None):
    name = prefix + "-" + suffix
    pod = {
        "restartPolicy": "Never",
        "nodeSelector": {
            "workload": "dashboard-analytics",
            "analytics-environment": "staging",
        },
        "tolerations": [
            {
                "key": "workload",
                "operator": "Equal",
                "value": "dashboard-analytics",
                "effect": "NoSchedule",
            }
        ],
        "automountServiceAccountToken": False,
        "containers": [
            {
                "name": "probe",
                "image": args.image,
                "command": ["node", "-e", code],
                "resources": {
                    "requests": {"cpu": "25m", "memory": "64Mi"},
                    "limits": {"cpu": "100m", "memory": "128Mi"},
                },
                "securityContext": {
                    "runAsNonRoot": True,
                    "runAsUser": 1000,
                    "allowPrivilegeEscalation": False,
                    "readOnlyRootFilesystem": True,
                    "capabilities": {"drop": ["ALL"]},
                    "seccompProfile": {"type": "RuntimeDefault"},
                },
            }
        ],
    }
    if dedicated:
        pod["nodeSelector"] = {
            "workload": "dashboard-analytics",
            "analytics-environment": "staging",
        }
        pod["tolerations"] = [
            {
                "key": "workload",
                "operator": "Equal",
                "value": "dashboard-analytics",
                "effect": "NoSchedule",
            }
        ]
    doc = {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "name": name,
            "namespace": namespace,
            "labels": {"dashboard-validation": prefix},
        },
        "spec": {
            "backoffLimit": 0,
            "activeDeadlineSeconds": 180,
            "ttlSecondsAfterFinished": 600,
            "template": {
                "metadata": {"labels": labels or {"dashboard-validation": prefix}},
                "spec": pod,
            },
        },
    }
    if args.execute:
        kube("create", "-f", "-", input=json.dumps(doc))
        created.append((namespace, name))
    return namespace, name


def wait_job(target):
    namespace, name = target
    until = time.monotonic() + 180
    while time.monotonic() < until:
        status = json.loads(kube("get", "job", name, "-n", namespace, "-o", "json"))[
            "status"
        ]
        if status.get("succeeded") or status.get("failed"):
            print(kube("logs", "job/" + name, "-n", namespace).strip(), flush=True)
            if not status.get("succeeded"):
                raise RuntimeError("Probe Job failed: " + name)
            return
        time.sleep(3)
    raise RuntimeError("Probe Job timed out: " + name)


if not args.execute:
    print(
        "Preview: same-namespace database allow + IMDS deny; unrelated staging database/search deny; gateway collector allow and unrelated collector deny. Jobs only; all deleted on exit."
    )
else:
    try:
        internal = job(
            NS,
            "internal",
            probe_js
            + "(async()=>{await new Promise(r=>setTimeout(r,5000));"
            + ";".join(
                f"await probe('{host}.{NS}.svc.cluster.local',{port},true)"
                for host, port in [
                    ("report-db", 3306),
                    ("analytics-state", 6379),
                    ("clickhouse", 8443),
                ]
            )
            + ";await probe('169.254.169.254',80,false)})().catch(()=>process.exit(1))",
            True,
        )
        unrelated = job(
            "staging",
            "unrelated",
            probe_js
            + "(async()=>{await new Promise(r=>setTimeout(r,5000));"
            + ";".join(
                f"await probe('{host}.{NS}.svc.cluster.local',{port},false)"
                for host, port in [
                    ("report-db", 3306),
                    ("analytics-state", 6379),
                    ("clickhouse", 8443),
                ]
            )
            + ";await probe('meilisearch.staging.svc.cluster.local',7700,false)})().catch(()=>process.exit(1))",
            True,
        )
        server = job(
            NS,
            "server",
            "const s=require('node:net').createServer(c=>c.end());s.listen(3011,'0.0.0.0',()=>console.log('probe server ready'));setTimeout(()=>s.close(),150000)",
            True,
            {"app": "collector", "dashboard-validation": prefix},
        )
        until = time.monotonic() + 120
        while time.monotonic() < until:
            pods = json.loads(
                kube(
                    "get", "pod", "-n", NS, "-l", "job-name=" + server[1], "-o", "json"
                )
            )["items"]
            if pods and pods[0]["status"].get("phase") == "Running":
                ip = pods[0]["status"]["podIP"]
                break
            time.sleep(3)
        else:
            raise RuntimeError("Probe server failed to start")
        gateway = job(
            "envoy",
            "gateway",
            probe_js
            + f"(async()=>{{await new Promise(r=>setTimeout(r,5000));await probe('{ip}',3011,true)}})().catch(()=>process.exit(1))",
        )
        blocked = job(
            "staging",
            "collector-deny",
            probe_js
            + f"(async()=>{{await new Promise(r=>setTimeout(r,5000));await probe('{ip}',3011,false)}})().catch(()=>process.exit(1))",
        )
        for target in [internal, unrelated, gateway, blocked]:
            wait_job(target)
        print("All staging network allow/deny probes passed.", flush=True)
    finally:
        for namespace, name in created:
            kube("delete", "job", name, "-n", namespace, "--wait=false")
