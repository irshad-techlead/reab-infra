"""Subprocess fault fixture for test_backup.py. Never calls AWS or Kubernetes."""

import importlib.util
import json
import os
from pathlib import Path
import signal
import sys
import time

spec = importlib.util.spec_from_file_location(
    "backup", Path(__file__).with_name("snapshot-backup.py")
)
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)
path = Path(os.environ["FIXTURE_STATE"])
marker = Path(os.environ["FIXTURE_MARKER"])
namespace = "dashboard-analytics-staging"


def read():
    return json.loads(path.read_text())


def write(value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value))
    temp.replace(path)


def kube(ns, *args, _input=None):
    value = read()
    if args[:2] == ("get", "pvc"):
        return json.dumps(
            {
                "items": [
                    {"metadata": {"name": f"data-{n}-0"}, "spec": {"volumeName": n}}
                    for n in backup.STATES
                ]
            }
        )
    if args[:2] == ("get", "pods"):
        return '{"items":[]}'
    if args[:2] == ("get", "pod"):
        if args[2] == os.environ["POD_NAME"]:
            return json.dumps(
                {
                    "metadata": {"uid": os.environ["POD_UID"]},
                    "status": {"phase": "Running"},
                }
            )
        return (
            json.dumps(
                {"metadata": {"uid": "original-uid"}, "status": {"phase": "Running"}}
            )
            if value.get("owner_active")
            else ""
        )
    if args[:2] == ("get", "configmap"):
        return json.dumps(value["journal"])
    if args[:2] == ("get", "cronjob"):
        return json.dumps(
            {"spec": {"suspend": value.get("cron_suspensions", {}).get(args[2], True)}}
        )
    if args[:2] == ("patch", "cronjob"):
        suspended = json.loads(args[-1])["spec"]["suspend"]
        value.setdefault("cron_suspensions", {})[args[2]] = suspended
        value["events"].append(f"suspend:{args[2]}:{suspended}")
        write(value)
        return ""
    if args[0] == "replace":
        row = json.loads(_input)
        if (
            row["metadata"]["resourceVersion"]
            != value["journal"]["metadata"]["resourceVersion"]
        ):
            raise RuntimeError("CAS conflict")
        row["metadata"]["resourceVersion"] = str(
            int(row["metadata"]["resourceVersion"]) + 1
        )
        value["journal"] = row
        write(value)
        return json.dumps(row)
    if args[:2] == ("get", "pv"):
        return command(["kubectl", "", "get", "pv", args[2]])
    if args[0] == "get":
        count = value["replicas"][args[1] + "/" + args[2]]
        if value["events"] and count:
            value["events"].append("ready:" + args[1] + "/" + args[2])
            write(value)
        return json.dumps(
            {
                "metadata": {"generation": 1},
                "spec": {"replicas": count},
                "status": {
                    "observedGeneration": 1,
                    "readyReplicas": count,
                    "availableReplicas": count,
                },
            }
        )
    if args[0] == "rollout":
        value["events"].append("ready:" + args[2])
        write(value)
        return ""
    if args[0] == "patch" and "--subresource=scale" in args:
        count = json.loads(args[-1])["spec"]["replicas"]
        target = args[1] + "/" + args[2]
        value["replicas"][target] = count
        value["events"].append(f"scale:{target}:{count}")
        write(value)
        if (
            os.environ.get("FIXTURE_KILL_RECOVERY") == "true"
            and count
            and target == "statefulset/analytics-state"
        ):
            marker.write_text("recovery-interrupted")
            time.sleep(120)
        return ""
    raise AssertionError(args)


def command(args):
    if args[0] == "aws":
        return ""
    name = args[4]
    return json.dumps(
        {
            "spec": {
                "claimRef": {"namespace": namespace, "name": f"data-{name}-0"},
                "csi": {
                    "driver": "ebs.csi.aws.com",
                    "volumeHandle": "vol-" + str(backup.STATES.index(name) + 1),
                },
            }
        }
    )


def aws(*args):
    if args[:2] == ("sts", "get-caller-identity"):
        return {"Account": "851725225123"}
    if args[:2] == ("ec2", "describe-volumes"):
        return {
            "Volumes": [
                {
                    "VolumeId": "vol-" + str(i + 1),
                    "Size": 1,
                    "Encrypted": True,
                    "State": "available",
                }
                for i in range(3)
            ]
        }
    if args[:2] == ("ec2", "create-snapshot"):
        marker.write_text("stopped")
        time.sleep(120)
    raise AssertionError(args)


backup.kube, backup.command, backup.aws = kube, command, aws
signal.signal(signal.SIGTERM, backup.cancelled)
signal.signal(signal.SIGINT, backup.cancelled)
backup.main()
