import datetime as dt
import json
import os

NAMESPACE = "Reab/WorkerGuard"
GROUP = "default-20260306195256187000000003"
CLUSTER = "reab"
UTC = dt.timezone.utc


def decide(now, floor, desired, recent, history):
    # Minimums only. Never request a termination or change the autoscaler ceiling.
    if floor not in (5, 6) or desired not in (5, 6):
        raise ValueError("unexpected capacity")
    if not recent or not all(recent):
        return 6, "unsafe or incomplete live signals"
    if floor == 5 and desired == 5:
        return 5, "healthy at five"
    local = now.astimezone(dt.timezone(dt.timedelta(hours=4)))
    if local.hour != 4:
        return 6, "outside low-load window"
    if not history:
        return 6, "insufficient seven-day headroom"
    return 5, "allow cluster autoscaler evaluation"


def evidence(cw, now, opening):
    def points(name, start, end, period):
        data = cw.get_metric_statistics(Namespace=NAMESPACE, MetricName=name,
            StartTime=start, EndTime=end, Period=period, Statistics=["Minimum", "SampleCount"])
        return {int(p["Timestamp"].timestamp()): p for p in data["Datapoints"]}
    # Five-minute intervals. Allow the most recent incomplete interval to arrive.
    epoch = int(now.timestamp())
    end = epoch // 300 * 300
    start = end - (3900 if opening else 900)
    live = points("Healthy", dt.datetime.fromtimestamp(start, UTC), now, 300)
    recent = [p["Minimum"] == 1 for p in live.values()]
    recent.append(all(i in live for i in range(start, end-300, 300)))
    recent.append(max(live, default=0) >= end-300)
    if not opening or not all(recent):
        return recent, False
    quiet = points("Quiet",dt.datetime.fromtimestamp(start,UTC),now,300)
    if not all(quiet.get(i,{}).get("Minimum")==1 for i in live):
        return recent, False
    # Cover all hours, including staging workdays and weekend peaks. A failed
    # capacity sample or missing quarter hour vetoes a smaller pool.
    stop = end // 900 * 900
    begin = stop - 7*86400
    history = points("CapacityOK", dt.datetime.fromtimestamp(begin, UTC), now, 900)
    passed = all(history.get(i, {}).get("SampleCount",0) >= 3 for i in range(begin,stop,900))
    return recent, passed and all(p["Minimum"] == 1 for p in history.values())


def handler(event, context):
    import boto3
    now = dt.datetime.now(UTC)
    eks = boto3.client("eks")
    cw = boto3.client("cloudwatch")
    identity = dict(clusterName=CLUSTER, nodegroupName=GROUP)
    node = eks.describe_nodegroup(**identity)["nodegroup"]
    size = node["scalingConfig"]
    floor, desired = size["minSize"], size["desiredSize"]
    if node["status"] != "ACTIVE" or size["maxSize"] != 6 or node["nodegroupArn"] != os.environ["NODE_ARN"]:
        raise RuntimeError("Unexpected group or update in progress")
    try:
        recent, history = evidence(cw, now, desired == 6 and now.hour == 0)
    except Exception as exc:
        print("Evidence read failed", type(exc).__name__)
        recent, history = [], False
    target, reason = decide(now, floor, desired, recent, history)
    if node["health"]["issues"]:
        target, reason = 6, "unhealthy group"
    if target != floor:
        response = eks.update_nodegroup_config(**identity, scalingConfig={"minSize": target})
        print("Minimum update", response["update"]["id"])
    result = dict(minimum=floor, desired=desired, target=target, reason=reason)
    print(json.dumps(result))
    return result
