"""Exercise actual staging alert expressions with the deployed promtool version."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import yaml

ROOT = Path(__file__).resolve().parents[2]
NS = "dashboard-analytics-staging"
NAMES = ["DashboardAnalyticsBackupFailed", "DashboardAnalyticsBackupRecoveryFailed", "DashboardArchiveRetentionFailed", "DashboardReportRefreshFailed"]


def series(metric, values, **labels):
    labels = {"namespace": NS, **labels}
    return {"series": metric + "{" + ",".join(f'{k}="{v}"' for k, v in labels.items()) + "}", "values": values}


def failed(cron, job, start=300):
    return [series("kube_job_status_start_time", f"{start}+0x12", job_name=job),
        series("kube_job_status_failed", "1+0x12", job_name=job),
        series("kube_job_owner", "1+0x12", job_name=job, owner_kind="CronJob", owner_name=cron)]


def success(cron, at=200):
    return series("kube_cronjob_status_last_successful_time", f"{at}+0x12", cronjob=cron)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--promtool", type=Path, required=True)
    parser.add_argument("--amtool", type=Path, required=True)
    args = parser.parse_args()
    docs = list(yaml.safe_load_all((ROOT / "manifests/analytics-pilot/staging/environment.yaml").read_text()))
    spec = next(d["spec"] for d in docs if d["kind"] == "PrometheusRule")
    rules = [r for g in spec["groups"] for r in g["rules"] if r["alert"] in NAMES]
    assert len(rules) == 4
    by_name = {r["alert"]: r for r in rules}

    def case(name, data, firing):
        observations = []
        for minute in [4, 6, 11]:
            for alert in NAMES:
                rule = by_name[alert]
                observations.append({"eval_time": f"{minute}m", "alertname": alert,
                    "exp_alerts": [{"exp_labels": rule["labels"], "exp_annotations": rule["annotations"]}]
                        if minute >= 5 and alert in firing else []})
        return {"name": name, "interval": "1m", "input_series": data, "alert_rule_test": observations}

    backup, recovery, retention = "analytics-backup", "analytics-backup-recovery", "dashboard-archive-retention"
    refresh = "dashboard-report-refresh"
    tests = [
        case("old backup failure clears after actual newer success", failed(backup, backup+"-old", 100)+[success(backup)], []),
        case("recovery failure has its own identity and is not a daily backup failure", failed(recovery, recovery+"-new")+[success(recovery)], [NAMES[1]]),
        case("multiple retries remain one stable alert without job IDs", failed(backup, backup+"-one", 250)+failed(backup, backup+"-two", 300)+[success(backup)], [NAMES[0]]),
        case("new recovery and retention success clear retained failed Jobs", failed(recovery, recovery+"-old", 100)+failed(retention, retention+"-old", 100)+[success(recovery),success(retention)], []),
        case("a matching name without CronJob ownership cannot raise backup alerts", [series("kube_job_status_start_time", "300+0x12", job_name=backup+"-unowned"),series("kube_job_status_failed", "1+0x12", job_name=backup+"-unowned")], []),
        case("a genuine retention failure still pages", failed(retention, retention+"-new")+[success(retention)], [NAMES[2]]),
        case("first backup failure pages even without a success metric", failed(backup, backup+"-first"), [NAMES[0]]),
        case("report refresh failure pages until a newer success", failed(refresh, refresh+"-new")+[success(refresh)], [NAMES[3]]),
        case("recovered report refresh clears retained failures", failed(refresh, refresh+"-old",100)+[success(refresh)], []),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp/"rules.yaml").write_text(yaml.safe_dump({"groups": [{"name": "dashboard-staging-failures", "rules": rules}]}))
        (tmp/"tests.yaml").write_text(yaml.safe_dump({"rule_files": ["rules.yaml"], "evaluation_interval": "1m", "tests": tests}))
        subprocess.run([str(args.promtool.resolve()), "check", "rules", str(tmp/"rules.yaml")], check=True)
        subprocess.run([str(args.promtool.resolve()), "test", "rules", str(tmp/"tests.yaml")], check=True)
        notification = next(d["spec"] for d in docs if d["kind"] == "AlertmanagerConfig")
        def route(node):
            out = {"receiver": node["receiver"]}
            if "matchers" in node:
                out["matchers"] = [m["name"]+m.get("matchType", "=")+json.dumps(m["value"]) for m in node["matchers"]]
            if "routes" in node: out["routes"] = [route(child) for child in node["routes"]]
            if "continue" in node: out["continue"] = node["continue"]
            return out
        scoped = route(notification["route"])
        # The operator injects the owning namespace matcher into this route.
        scoped.setdefault("matchers", []).append('namespace="'+NS+'"')
        config = {"route": {"receiver": "unmatched", "routes": [scoped]},
            "receivers": [{"name": "unmatched"}, *[{"name": r["name"]} for r in notification["receivers"]]]}
        path = tmp/"routing.yaml";path.write_text(yaml.safe_dump(config))
        subprocess.run([str(args.amtool.resolve()), "check-config", str(path)], check=True)
        for alert, severity, resource, expected in [
            ("KubeQuotaFullyUsed", "info", "persistentvolumeclaims", "dashboard-staging-informational"),
            ("InfoInhibitor", "none", "", "dashboard-staging-informational"),
            ("KubeQuotaAlmostFull", "info", "limits.memory", "dashboard-staging-informational"),
            ("KubeQuotaFullyUsed", "warning", "persistentvolumeclaims", "dashboard-staging-email"),
            ("DashboardAnalyticsDiskLow", "warning", "", "dashboard-staging-email"),
            ("DashboardAnalyticsBackupRecoveryFailed", "critical", "", "dashboard-staging-email"),
            ("DashboardAnalyticsWorkerUnavailable", "critical", "", "dashboard-staging-email"),
        ]:
            subprocess.run([str(args.amtool.resolve()), "config", "routes", "test", "--config.file="+str(path), "--verify.receivers="+expected,
                "namespace="+json.dumps(NS), "alertname="+json.dumps(alert), "severity="+json.dumps(severity), "resource="+json.dumps(resource)], check=True)
        subprocess.run([str(args.amtool.resolve()), "config", "routes", "test", "--config.file="+str(path), "--verify.receivers=unmatched",
            "namespace=production", "alertname=KubeQuotaFullyUsed", "severity=info"], check=True)
        for cron in [backup,recovery,retention,refresh,"dashboard-budget-renewal"]:
            subprocess.run([str(args.amtool.resolve()), "config", "routes", "test", "--config.file="+str(path), "--verify.receivers=dashboard-staging-informational",
                "namespace="+NS, "alertname=KubeJobFailed", "severity=warning", "job_name="+cron+"-29885940"], check=True)
        for job in ["unrelated-29885940", "analytics-backup-manual-test"]:
            subprocess.run([str(args.amtool.resolve()), "config", "routes", "test", "--config.file="+str(path), "--verify.receivers=dashboard-staging-email",
                "namespace="+NS, "alertname=KubeJobFailed", "severity=warning", "job_name="+job], check=True)
        subprocess.run([str(args.amtool.resolve()), "config", "routes", "test", "--config.file="+str(path), "--verify.receivers=dashboard-staging-email",
            "namespace="+NS, "alertname=DashboardReportRefreshFailed", "severity=critical"], check=True)
        subprocess.run([str(args.amtool.resolve()), "config", "routes", "test", "--config.file="+str(path), "--verify.receivers=unmatched",
            "namespace=production", "alertname=KubeJobFailed", "severity=warning", "job_name="+backup+"-29885940"], check=True)
    print("Nine staging alert timing, ownership, retry-identity and recovery cases passed")
    print("Seventeen actual Alertmanager severity/destination/isolation cases passed")


if __name__ == "__main__":
    main()
