"""Cold, consistent pilot backup. Default is read-only plan; no application DB access.

Usage: python3 snapshot-backup.py dashboard-analytics-staging [--execute]
Requires AWS CLI, kubectl, reviewed context and an existing isolated pilot namespace.
"""

import json, os, re, signal, subprocess, sys, time
import ipaddress
from urllib.request import build_opener, ProxyHandler
from uuid import uuid4
from pathlib import Path
from datetime import datetime, timezone


def command(args):
    result = subprocess.run(
        args, check=True, capture_output=True, text=True, timeout=90
    )
    return result.stdout


def aws(*args):
    value = command(["aws", "--region", "eu-west-1", *args, "--output", "json"])
    return json.loads(value) if value.strip() else {}


def kubectl_args():
    args = ["kubectl", "--cache-dir=/tmp/kube-cache", "--request-timeout=80s"]
    host = os.environ.get("KUBERNETES_SERVICE_HOST")
    if host:
        # Explicit tokenFile config works with the pinned kubectl in the ops
        # image; credentials never enter argv, logs or the ConfigMap journal.
        base = "/var/run/secrets/kubernetes.io/serviceaccount"
        config = {
            "apiVersion": "v1",
            "kind": "Config",
            "clusters": [
                {
                    "name": "pod",
                    "cluster": {
                        "server": f"https://{host}:{os.environ.get('KUBERNETES_SERVICE_PORT','443')}",
                        "certificate-authority": base + "/ca.crt",
                    },
                }
            ],
            "users": [{"name": "pod", "user": {"tokenFile": base + "/token"}}],
            "contexts": [{"name": "pod", "context": {"cluster": "pod", "user": "pod"}}],
            "current-context": "pod",
        }
        path = "/tmp/analytics-backup-kubeconfig.json"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            json.dump(config, handle)
        args.append("--kubeconfig=" + path)
    return args


def kube(namespace, *args, _input=None):
    argv = [*kubectl_args(), "-n", namespace, *args]
    if _input is not None:
        return subprocess.run(
            argv, input=_input, check=True, capture_output=True, text=True, timeout=90
        ).stdout
    return command(argv)


def wait_gone(namespace, names):
    until = time.monotonic() + 240
    selector = "app in (" + ",".join(names) + ")"
    while any(
        p.get("status", {}).get("phase") not in ["Succeeded", "Failed"]
        for p in json.loads(
            kube(namespace, "get", "pods", "-l", selector, "-o", "json")
        )["items"]
    ):
        if time.monotonic() > until:
            raise RuntimeError("Workloads did not stop cleanly; snapshot cancelled")
        time.sleep(3)


def scale(namespace, kind, name, count):
    # The active cohort omits replicas from Git. Keep runtime field ownership
    # with Flux's supported operational manager so SSA cleanup cannot reset it.
    # Patching only /scale preserves the existing named-resource RBAC boundary.
    kube(namespace, "patch", kind, name, "--subresource=scale", "--type=merge",
         "--field-manager=flux-client-side-apply", "-p",
         json.dumps({"spec": {"replicas": count}}))


DEPLOYMENTS = ["collector", "processor", "worker", "relay"]
STATES = ["analytics-state", "clickhouse", "report-db"]
WORKLOADS = [("deployment", n) for n in DEPLOYMENTS] + [
    ("statefulset", n) for n in STATES
]
JOURNAL = "analytics-backup-state"
MAINTENANCE_CRONS = ["dashboard-report-refresh", "dashboard-archive-retention"]


def suspend_cron(namespace, name, suspended):
    if name not in MAINTENANCE_CRONS or type(suspended) is not bool:
        raise ValueError("Invalid maintenance schedule")
    kube(
        namespace,
        "patch",
        "cronjob",
        name,
        "--type=merge",
        "--field-manager=flux-client-side-apply",
        "-p",
        json.dumps({"spec": {"suspend": suspended}}),
    )


def journal(namespace):
    return json.loads(kube(namespace, "get", "configmap", JOURNAL, "-o", "json"))


def save_journal(namespace, row, state):
    # Kubernetes resourceVersion is the compare-and-swap fence. This ConfigMap
    # is pre-created; the service account cannot create arbitrary configmaps.
    row["data"] = {"state": json.dumps(state, separators=(",", ":"))}
    return json.loads(
        kube(namespace, "replace", "-f", "-", "-o", "json", _input=json.dumps(row))
    )


def state_of(row):
    state = json.loads(row.get("data", {}).get("state", "{}"))
    if state:
        schedules = state.get("cron_suspensions", {})
        if (
            not isinstance(schedules, dict)
            or not set(schedules) <= set(MAINTENANCE_CRONS)
            or any(type(v) is not bool for v in schedules.values())
        ):
            raise ValueError(
                "Invalid persisted schedule journal; manual repair required"
            )
        expected = {f"{k}/{n}" for k, n in WORKLOADS}
        if set(state.get("replicas", {})) != expected or any(
            type(v) is not int or v < 0 or v > 1 for v in state["replicas"].values()
        ):
            raise ValueError(
                "Invalid persisted replica journal; manual repair required"
            )
    return state


def owner_finished(namespace, state):
    # Never recover over a live process. Pod UID prevents a reused name from
    # being mistaken for the original owner. Deadline/eviction handles lost nodes.
    value = kube(
        namespace, "get", "pod", state["pod"], "--ignore-not-found", "-o", "json"
    )
    if not value.strip():
        return True
    pod = json.loads(value)
    return pod["metadata"]["uid"] != state["pod_uid"] or pod.get("status", {}).get(
        "phase"
    ) in ["Succeeded", "Failed"]


def running_owner(namespace):
    name, uid = os.environ["POD_NAME"], os.environ["POD_UID"]
    pod = json.loads(kube(namespace, "get", "pod", name, "-o", "json"))
    if pod["metadata"]["uid"] != uid or pod.get("status", {}).get("phase") != "Running":
        raise RuntimeError("Run backup/recovery inside its owning live Kubernetes Job")
    return name, uid


def collector_recovered(namespace, count, owned):
    """Process/state recovery can succeed while collection admission stays shut."""
    pods = json.loads(kube(namespace, "get", "pods", "-l", "app=collector", "-o", "json"))["items"]
    live = [p for p in pods if p.get("status", {}).get("phase") not in ["Succeeded", "Failed"]]
    if len(live) != count:
        return False
    for pod in live:
        owned()
        status = pod.get("status", {})
        if pod.get("metadata", {}).get("deletionTimestamp") or status.get("phase") != "Running":
            return False
        try:
            address = ipaddress.ip_address(status["podIP"])
            if not any(address in ipaddress.ip_network(network) for network in ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"]):
                return False
            host = f"[{address}]" if address.version == 6 else str(address)
            # Avoid unready Service endpoints and never use an external proxy.
            with build_opener(ProxyHandler({})).open(f"http://{host}:3011/analytics/health/recovery", timeout=2) as response:
                body = response.read(4097)
                if len(body) > 4096:
                    return False
                result = json.loads(body)
                if result != {"status": "ready", "admission": "open"} and result != {"status": "ready", "admission": "closed"}:
                    return False
        except (OSError, ValueError, KeyError):
            return False
    return True


def wait_ready(namespace, kind, name, count, owned):
    deadline = time.monotonic() + 75
    while True:
        owned()
        row = json.loads(kube(namespace, "get", kind, name, "-o", "json"))
        status = row.get("status", {})
        ready = "availableReplicas" if kind == "deployment" else "readyReplicas"
        if (
            row["spec"]["replicas"] == count
            and status.get("observedGeneration", 0) >= row["metadata"]["generation"]
            and status.get(ready, 0) >= count
        ):
            return
        if (kind == "deployment" and name == "collector" and row["spec"]["replicas"] == count
                and status.get("observedGeneration", 0) >= row["metadata"]["generation"]
                and collector_recovered(namespace, count, owned)):
            print("Collector process/state recovered; collection admission gates remain unchanged")
            return
        if time.monotonic() > deadline:
            raise RuntimeError(
                "Workload readiness timed out; original counts remain journaled"
            )
        time.sleep(2)


def restore(namespace, state, owned):
    # Always restart databases and verify readiness before resuming producers.
    for kind, names in [("statefulset", STATES), ("deployment", DEPLOYMENTS)]:
        for name in names:
            owned()
            count = state["replicas"][f"{kind}/{name}"]
            scale(namespace, kind, name, count)
        for name in names:
            if state["replicas"][f"{kind}/{name}"]:
                owned()
                wait_ready(
                    namespace, kind, name, state["replicas"][f"{kind}/{name}"], owned
                )
    # Resume scheduled work only after all originally requested services are
    # healthy. Older replica-only journals remain recoverable without inventing
    # the former state of a schedule they never changed.
    for name, suspended in state.get("cron_suspensions", {}).items():
        owned()
        suspend_cron(namespace, name, suspended)


def recover(namespace):
    row = journal(namespace)
    state = state_of(row)
    if not state:
        return
    if not owner_finished(namespace, state):
        print("Backup owner is still active; recovery deferred")
        return
    running_owner(namespace)
    # Claim recovery with CAS before scaling anything. A killed recovery job is
    # itself recoverable on the next run, using the same original replica counts.
    state.update(
        owner=str(uuid4()),
        pod=os.environ["POD_NAME"],
        pod_uid=os.environ["POD_UID"],
        phase="recovering",
    )
    row = save_journal(namespace, row, state)

    def owned():
        if state_of(journal(namespace)).get("owner") != state["owner"]:
            raise RuntimeError("Backup journal ownership lost")

    restore(namespace, state, owned)
    owned()
    save_journal(namespace, journal(namespace), {})
    print("Persisted workload replicas recovered")


def obsolete_snapshots(rows):
    groups = {}
    for row in rows:
        tags = {t["Key"]: t["Value"] for t in row.get("Tags", [])}
        if row["State"] == "completed" and "BackupGeneration" in tags:
            groups.setdefault(tags["BackupGeneration"], []).append(row)
    complete = [
        key
        for key, values in groups.items()
        if len(values) == 3 and len({v["VolumeId"] for v in values}) == 3
    ]
    return [
        row["SnapshotId"]
        for key in sorted(complete, reverse=True)[2:]
        for row in groups[key]
    ]


def main():
    namespace = sys.argv[1] if len(sys.argv) > 1 else ""
    if namespace not in [
        "dashboard-analytics-production",
        "dashboard-analytics-staging",
    ]:
        raise ValueError("Explicit isolated pilot namespace required")
    recovery = sys.argv[2:] == ["--recover"]
    execute = sys.argv[2:] == ["--execute"]
    if sys.argv[2:] not in [[], ["--execute"], ["--recover"]]:
        raise ValueError("Unexpected backup arguments")
    if (execute or recovery) and os.environ.get("ANALYTICS_BACKUP_EXECUTE") != "true":
        raise ValueError("Explicit backup execute flag required")
    if recovery:
        recover(namespace)
        return
    if aws("sts", "get-caller-identity")["Account"] != "851725225123":
        raise ValueError("Wrong AWS account")
    claims = json.loads(kube(namespace, "get", "pvc", "-o", "json"))["items"]
    names = {"data-clickhouse-0", "data-report-db-0", "data-analytics-state-0"}
    if {c["metadata"]["name"] for c in claims} != names:
        raise ValueError("Exactly the three pilot claims must exist")
    volumes = []
    for claim in claims:
        pv = json.loads(
            kube(namespace, "get", "pv", claim["spec"]["volumeName"], "-o", "json")
        )
        if (
            pv["spec"]["claimRef"]["namespace"] != namespace
            or pv["spec"]["claimRef"]["name"] != claim["metadata"]["name"]
        ):
            raise ValueError("PVC ownership mismatch")
        csi = pv["spec"].get("csi", {})
        if csi.get("driver") != "ebs.csi.aws.com" or not re.fullmatch(
            r"vol-[a-f0-9]+", csi.get("volumeHandle", "")
        ):
            raise ValueError("Expected EBS CSI volume")
        volumes.append(csi["volumeHandle"])
    info = aws("ec2", "describe-volumes", "--volume-ids", *volumes)["Volumes"]
    if (
        len(info) != 3
        or sum(v["Size"] for v in info) > 120
        or any(not v["Encrypted"] for v in info)
    ):
        raise ValueError("Volume count/encryption/budget mismatch")
    print(
        json.dumps(
            {
                "namespace": namespace,
                "volumes": volumes,
                "total_GiB": sum(v["Size"] for v in info),
                "mode": "execute" if execute else "read_only_plan",
            }
        )
    )
    if not execute:
        return
    deployments, states = DEPLOYMENTS, STATES
    running_owner(namespace)
    row = journal(namespace)
    if state_of(row):
        raise RuntimeError("Unfinished backup exists; run recovery before a new backup")
    replicas = {
        f"{kind}/{name}": json.loads(kube(namespace, "get", kind, name, "-o", "json"))[
            "spec"
        ]["replicas"]
        for kind, name in WORKLOADS
    }
    cron_suspensions = {}
    for name in MAINTENANCE_CRONS:
        value = kube(
            namespace, "get", "cronjob", name, "--ignore-not-found", "-o", "json"
        )
        if value.strip():
            cron_suspensions[name] = json.loads(value)["spec"].get("suspend", False)
    state = dict(
        owner=str(uuid4()),
        pod=os.environ["POD_NAME"],
        pod_uid=os.environ["POD_UID"],
        phase="stopping",
        replicas=replicas,
        cron_suspensions=cron_suspensions,
    )
    state_of({"data": {"state": json.dumps(state)}})
    save_journal(namespace, row, state)  # Durable before the first scale mutation.

    def owned():
        if state_of(journal(namespace)).get("owner") != state["owner"]:
            raise RuntimeError("Backup journal ownership lost")

    original_scale = scale

    def fenced_scale(ns, kind, name, count):
        owned()
        original_scale(ns, kind, name, count)

    generation = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    snapshots = []
    try:
        for name in cron_suspensions:
            owned()
            suspend_cron(namespace, name, True)
        for name in deployments:
            fenced_scale(namespace, "deployment", name, 0)
        wait_gone(namespace, deployments)
        # Stop admission before DB shutdown. The main application is never scaled.
        fenced_scale(namespace, "statefulset", "analytics-state", 0)
        wait_gone(namespace, ["analytics-state"])
        for name in ["clickhouse", "report-db"]:
            fenced_scale(namespace, "statefulset", name, 0)
        wait_gone(namespace, ["clickhouse", "report-db"])
        until = time.monotonic() + 180
        while any(
            v["State"] != "available"
            for v in aws("ec2", "describe-volumes", "--volume-ids", *volumes)["Volumes"]
        ):
            if time.monotonic() > until:
                raise RuntimeError("Volumes did not detach; snapshot cancelled")
            time.sleep(3)
        state["phase"] = "snapshotting"
        save_journal(namespace, journal(namespace), state)
        tags = [
            {"Key": "Project", "Value": "dashboard-pilot"},
            {"Key": "BackupNamespace", "Value": namespace},
            {"Key": "BackupGeneration", "Value": generation},
        ]
        for volume in volumes:
            owned()
            row = aws(
                "ec2",
                "create-snapshot",
                "--volume-id",
                volume,
                "--description",
                f"{namespace} stopped workload backup {generation}",
                "--tag-specifications",
                json.dumps([{"ResourceType": "snapshot", "Tags": tags}]),
            )
            snapshots.append(row["SnapshotId"])
    finally:
        # SIGTERM follows this path. SIGKILL/OOM/node loss is handled by the
        # separate recovery CronJob using the same durable journal.
        owned()
        state["phase"] = "resuming"
        save_journal(namespace, journal(namespace), state)
        restore(namespace, state, owned)
        owned()
        save_journal(namespace, journal(namespace), {})
    # Point-in-time requests have completed; resume service before waiting for copies.
    deadline = time.monotonic() + 900
    while True:
        copies = aws("ec2", "describe-snapshots", "--snapshot-ids", *snapshots)[
            "Snapshots"
        ]
        if len(copies) == 3 and all(s["State"] == "completed" for s in copies):
            break
        if any(s["State"] == "error" for s in copies) or time.monotonic() > deadline:
            raise RuntimeError("Snapshot copies incomplete; workloads already resumed")
        time.sleep(10)
    rows = aws(
        "ec2",
        "describe-snapshots",
        "--owner-ids",
        "self",
        "--filters",
        f"Name=tag:Project,Values=dashboard-pilot",
        f"Name=tag:BackupNamespace,Values={namespace}",
    )["Snapshots"]
    for snapshot in obsolete_snapshots(rows):
        aws("ec2", "delete-snapshot", "--snapshot-id", snapshot)
    print(
        json.dumps(
            {
                "generation": generation,
                "snapshots": snapshots,
                "status": "completed",
                "retained_complete_generations": 2,
            }
        )
    )


def cancelled(_signal, _frame):
    # Handle once so a second graceful termination cannot interrupt restoration.
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    raise InterruptedError("Backup cancelled")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, cancelled)
    signal.signal(signal.SIGINT, cancelled)
    try:
        main()
    except Exception:
        print(
            "Pilot backup failed. Review stopped workloads, partial snapshots and original replica counts before retrying.",
            file=sys.stderr,
        )
        sys.exit(1)
