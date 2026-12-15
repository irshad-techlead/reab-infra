"""Reconcile the staging workday without ever controlling production or nodes."""
import json
import os
import ssl
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

DUBAI = timezone(timedelta(hours=4))
TOKEN = Path("/var/run/secrets/kubernetes.io/serviceaccount")
KEDA = "/apis/keda.sh/v1alpha1/namespaces/staging/scaledobjects/backend-scaledobject"
CRON = "/apis/batch/v1/namespaces/staging/cronjobs/staging-workday"
UNTIL = "ops.reab.com/awake-until"
PAUSE = "autoscaling.keda.sh/paused-replicas"
OWNER = "ops.reab.com/workday-paused"
APPS = {
    "admin": 1, "frontend": 1, "topup": 1, "content-moderation": 1,
    "recommendation-ai": 1, "recommendation-cache-worker": 1,
    "gorse": 1, "gorse-serving": 1, "dozzle": 1, "dozzle-topup": 1,
    "qa-start-lock-candidate": 1, "reab-chat-calls-qa": 2,
    "reab-chat-calls-signal-qa": 1, "reab-chat-push-core": 1,
    "reab-chat-sandbox": 1, "reab-chat-signal-qa": 2,
}
STORES = [
    ("staging", "statefulsets", "reab-chat-calls-qa-postgres"),
    ("staging", "statefulsets", "reab-chat-sandbox-postgres"),
    ("staging", "statefulsets", "reab-chat-signal-qa-postgres"),
    ("qdrant-staging", "statefulsets", "qdrant"),
    ("gorse-redis-staging", "statefulsets", "gorse-redis-master"),
    ("proxysql-staging", "deployments", "proxysql"),
]


def open_now(now, until):
    if os.getenv("STAGING_ALWAYS_ON") == "true":
        return True
    local = now.astimezone(DUBAI)
    return (local.weekday() < 5 and 450 <= local.hour * 60 + local.minute < 1200
            or now.timestamp() < int(until or 0))


def api(path, patch=None):
    headers = {"Authorization": "Bearer " + (TOKEN / "token").read_text().strip()}
    data = None
    if patch is not None:
        headers["Content-Type"] = "application/merge-patch+json"
        data = json.dumps(patch).encode()
        if os.getenv("PREFLIGHT"):
            path += "?dryRun=All"
    req = Request("https://kubernetes.default.svc" + path, data=data, headers=headers,
                  method="GET" if patch is None else "PATCH")
    with urlopen(req, context=ssl.create_default_context(cafile=str(TOKEN / "ca.crt")), timeout=6) as res:
        return json.load(res)


def scale(ns, kind, name, desired):
    path = f"/apis/apps/v1/namespaces/{ns}/{kind}/{name}/scale"
    try:
        scale_obj = api(path)
    except HTTPError as error:
        if error.code == 404 and (name.startswith("qa-") or name.startswith("reab-chat-")):
            return True
        raise
    # Scale v1 omits spec.replicas when it is zero.
    old = scale_obj["spec"].get("replicas", 0)
    # Never reduce a positive daytime HPA count or fight a manual scale-up.
    if bool(old) != bool(desired):
        api(path, {"metadata": {"resourceVersion": scale_obj["metadata"]["resourceVersion"]},
                   "spec": {"replicas": desired}})
        print(ns, name, old, "->", desired, flush=True)
    if desired:
        return old > 0
    return old == 0 and scale_obj.get("status", {}).get("replicas", 0) == 0


def backend(awake):
    obj = api(KEDA)
    meta = obj["metadata"]
    annotations = meta.get("annotations") or {}
    ours = annotations.get(OWNER) == "true"
    if ours and annotations.get(PAUSE) != "0":
        raise RuntimeError("backend pause ownership changed")
    if not ours and any(k.startswith("autoscaling.keda.sh/paused") for k in annotations):
        raise RuntimeError("independent KEDA pause in effect")
    if ours == awake:
        api(KEDA, {"metadata": {"resourceVersion": meta["resourceVersion"],
                               "annotations": {PAUSE: None if awake else "0",
                                               OWNER: None if awake else "true"}}})
    # KEDA owns backend scaling. Do not stop dependencies until it drains.
    if not awake:
        status = api("/apis/apps/v1/namespaces/staging/deployments/backend/scale")
        return status["spec"].get("replicas", 0) == 0 and status.get("status", {}).get("replicas", 0) == 0
    return True


def reconcile(awake, preflight=False):
    print("Dubai staging workday", "awake" if awake else "sleep", "preflight" if preflight else "live")
    errors = []

    def run(fn, *args):
        try:
            return fn(*args)
        except Exception as exc:
            errors.append((fn.__name__, args, str(exc)))
            return False

    if awake:
        started = [run(scale, *target, 1) for target in STORES]
        if not all(started):
            # Allow time for disk attachment before starting migrations. Pods
            # still use their normal startup retries and readiness checks.
            time.sleep(60)
    drained = run(backend, awake)
    for name, count in APPS.items():
        stopped = run(scale, "staging", "deployments", name, count if awake else 0)
        drained = stopped and drained
    if not awake and (drained or preflight):
        for target in STORES:
            run(scale, *target, 0)
    if errors:
        raise RuntimeError(errors)
    print("reconciled" if awake or drained or preflight else "waiting for apps to drain before stopping stores")


if __name__ == "__main__":
    override = (api(CRON)["metadata"].get("annotations") or {}).get(UNTIL)
    testing = bool(os.getenv("PREFLIGHT"))
    reconcile(False if testing else open_now(datetime.now(timezone.utc), override), testing)
