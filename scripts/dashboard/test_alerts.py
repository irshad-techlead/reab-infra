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


def suspension(cron, values="0+0x12"):
    return series("kube_cronjob_spec_suspend", values, cronjob=cron)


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
    relay_docs = list(yaml.safe_load_all(
        (ROOT / "manifests/analytics-pilot/staging-relay-egress/resources.yaml").read_text()))
    relay_rules = [r for d in relay_docs if d["kind"] == "PrometheusRule"
        for g in d["spec"]["groups"] for r in g["rules"]
        if r["alert"] == "DashboardRelayDnsStale"]
    assert len(relay_rules) == 1
    relay_rule = relay_rules[0]

    def case(name, data, firing, suspended_at=()):
        observations = []
        for minute in [4, 6, 11]:
            for alert in NAMES:
                rule = by_name[alert]
                observations.append({"eval_time": f"{minute}m", "alertname": alert,
                    "exp_alerts": [{"exp_labels": rule["labels"], "exp_annotations": rule["annotations"]}]
                        if minute >= 5 and minute not in suspended_at and alert in firing else []})
        return {"name": name, "interval": "1m", "input_series": data, "alert_rule_test": observations}

    backup, recovery, retention = "analytics-backup", "analytics-backup-recovery", "dashboard-archive-retention"
    refresh = "dashboard-report-refresh"
    enabled = [suspension(cron) for cron in (backup, recovery, retention, refresh)]
    tests = [
        case("old backup failure clears after actual newer success", enabled+failed(backup, backup+"-old", 100)+[success(backup)], []),
        case("recovery failure has its own identity and is not a daily backup failure", enabled+failed(recovery, recovery+"-new")+[success(recovery)], [NAMES[1]]),
        case("multiple retries remain one stable alert without job IDs", enabled+failed(backup, backup+"-one", 250)+failed(backup, backup+"-two", 300)+[success(backup)], [NAMES[0]]),
        case("new recovery and retention success clear retained failed Jobs", enabled+failed(recovery, recovery+"-old", 100)+failed(retention, retention+"-old", 100)+[success(recovery),success(retention)], []),
        case("a matching name without CronJob ownership cannot raise backup alerts", enabled+[series("kube_job_status_start_time", "300+0x12", job_name=backup+"-unowned"),series("kube_job_status_failed", "1+0x12", job_name=backup+"-unowned")], []),
        case("a genuine retention failure still pages", enabled+failed(retention, retention+"-new")+[success(retention)], [NAMES[2]]),
        case("first backup failure pages even without a success metric", enabled+failed(backup, backup+"-first"), [NAMES[0]]),
        case("missing suspension telemetry does not hide a failure", failed(backup, backup+"-first"), [NAMES[0]]),
        case("report refresh failure pages until a newer success", enabled+failed(refresh, refresh+"-new")+[success(refresh)], [NAMES[3]]),
        case("recovered report refresh clears retained failures", enabled+failed(refresh, refresh+"-old",100)+[success(refresh)], []),
        case("suspended jobs do not page for retained failures",
            [suspension(cron, "1+0x12") for cron in (backup, recovery, retention, refresh)]
            + [metric for cron in (backup, recovery, retention, refresh) for metric in failed(cron, cron+"-old")], []),
        case("suspending an enabled job clears its active alert",
            [suspension(retention, "0+0x6 1+0x5")]+failed(retention, retention+"-new"), [NAMES[2]], suspended_at=[11]),
    ]
    relay = "relay-rds-egress"
    def relay_case(name, data, firing_at=()):
        return {"name": name, "interval": "1m", "input_series": data,
            "alert_rule_test": [{"eval_time": f"{minute}m", "alertname": relay_rule["alert"],
                "exp_alerts": [{"exp_labels": {"cronjob": relay, **relay_rule["labels"]},
                    "exp_annotations": relay_rule["annotations"]}] if minute in firing_at else []}
                for minute in [4, 6, 7, 11]]}
    relay_metrics = [series("kube_cronjob_created", "0+0x12", cronjob=relay),
        series("kube_cronjob_spec_suspend", "0+0x12", cronjob=relay)]
    tests.extend([
        relay_case("recovered relay job does not page for its retained failed Job",
            relay_metrics + failed(relay, relay+"-29894875", 100)
            + [series("kube_cronjob_status_last_successful_time", "0+60x12", cronjob=relay)]),
        relay_case("relay that stops refreshing still pages",
            relay_metrics + [success(relay, 0)], [6, 7, 11]),
        relay_case("first relay failure pages without a previous successful run",
            relay_metrics, [6, 7, 11]),
        relay_case("relay alert clears after the next actual successful refresh",
            relay_metrics + [series("kube_cronjob_status_last_successful_time",
                "0+0x6 420+60x5", cronjob=relay)], [6]),
        relay_case("suspended relay does not page",
            [series("kube_cronjob_created", "0+0x12", cronjob=relay),
             series("kube_cronjob_spec_suspend", "1+0x12", cronjob=relay), success(relay, 0)]),
        relay_case("staging relay rule cannot page for production metrics",
            [series("kube_cronjob_created", "0+0x12", cronjob=relay, namespace="production"),
             series("kube_cronjob_spec_suspend", "0+0x12", cronjob=relay, namespace="production")]),
    ])
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp/"rules.yaml").write_text(yaml.safe_dump({"groups": [{"name": "dashboard-staging-failures", "rules": rules + relay_rules}]}))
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
            ("DashboardRelayDnsStale", "critical", "", "dashboard-staging-email"),
        ]:
            subprocess.run([str(args.amtool.resolve()), "config", "routes", "test", "--config.file="+str(path), "--verify.receivers="+expected,
                "namespace="+json.dumps(NS), "alertname="+json.dumps(alert), "severity="+json.dumps(severity), "resource="+json.dumps(resource)], check=True)
        subprocess.run([str(args.amtool.resolve()), "config", "routes", "test", "--config.file="+str(path), "--verify.receivers=unmatched",
            "namespace=production", "alertname=KubeQuotaFullyUsed", "severity=info"], check=True)
        for cron in [backup,recovery,retention,refresh,"dashboard-budget-renewal",relay]:
            subprocess.run([str(args.amtool.resolve()), "config", "routes", "test", "--config.file="+str(path), "--verify.receivers=dashboard-staging-informational",
                "namespace="+NS, "alertname=KubeJobFailed", "severity=warning", "job_name="+cron+"-29885940"], check=True)
        for job in ["unrelated-29885940", "analytics-backup-manual-test", "relay-rds-egress-manual-test"]:
            subprocess.run([str(args.amtool.resolve()), "config", "routes", "test", "--config.file="+str(path), "--verify.receivers=dashboard-staging-email",
                "namespace="+NS, "alertname=KubeJobFailed", "severity=warning", "job_name="+job], check=True)
        subprocess.run([str(args.amtool.resolve()), "config", "routes", "test", "--config.file="+str(path), "--verify.receivers=dashboard-staging-email",
            "namespace="+NS, "alertname=DashboardReportRefreshFailed", "severity=critical"], check=True)
        subprocess.run([str(args.amtool.resolve()), "config", "routes", "test", "--config.file="+str(path), "--verify.receivers=unmatched",
            "namespace=production", "alertname=KubeJobFailed", "severity=warning", "job_name="+backup+"-29885940"], check=True)
        subprocess.run([str(args.amtool.resolve()), "config", "routes", "test", "--config.file="+str(path), "--verify.receivers=unmatched",
            "namespace=production", "alertname=KubeJobFailed", "severity=warning", "job_name="+relay+"-29894875"], check=True)
        # Unapplied production candidate: use the real router to prove severity,
        # maintenance recovery and cross-environment isolation before promotion.
        production = yaml.safe_load((ROOT / "manifests/analytics-pilot/production-preparation/alertmanager.yaml").read_text())["spec"]
        scoped = route(production["route"])
        scoped.setdefault("matchers", []).append('namespace="dashboard-analytics-production"')
        config = {"route": {"receiver": "unmatched", "routes": [scoped]},
            "receivers": [{"name": "unmatched"}, *[{"name": r["name"]} for r in production["receivers"]]]}
        path = tmp/"production-routing.yaml"; path.write_text(yaml.safe_dump(config))
        subprocess.run([str(args.amtool.resolve()), "check-config", str(path)], check=True)
        production_cases = [
            ("dashboard-analytics-production", "DashboardAnalyticsBackupFailed", "critical", "", "dashboard-production-email"),
            ("dashboard-analytics-production", "DashboardAnalyticsDiskLow", "warning", "", "dashboard-production-email"),
            ("dashboard-analytics-production", "InfoInhibitor", "none", "", "dashboard-production-informational"),
            ("dashboard-analytics-production", "KubeJobFailed", "warning", "dashboard-archive-retention-123", "dashboard-production-informational"),
            ("dashboard-analytics-production", "KubeJobFailed", "warning", "analytics-backup-recovery-123", "dashboard-production-informational"),
            ("dashboard-analytics-production", "KubeJobFailed", "warning", "unknown-123", "dashboard-production-email"),
            ("dashboard-analytics-production", "KubeJobFailed", "warning", "dashboard-budget-renewal-123", "dashboard-production-informational"),
            (NS, "DashboardAnalyticsBackupFailed", "critical", "", "unmatched"),
            ("production", "KubeJobFailed", "critical", "analytics-backup-123", "unmatched"),
        ]
        for namespace, alert, severity, job, expected in production_cases:
            subprocess.run([str(args.amtool.resolve()), "config", "routes", "test", "--config.file="+str(path), "--verify.receivers="+expected,
                "namespace="+namespace, "alertname="+alert, "severity="+severity, "job_name="+job], check=True)
    print(f"{len(tests)} staging alert timing, ownership, retry-identity and recovery cases passed")
    print("21 staging + 9 prepared production Alertmanager severity/destination/isolation cases passed")


if __name__ == "__main__":
    main()
