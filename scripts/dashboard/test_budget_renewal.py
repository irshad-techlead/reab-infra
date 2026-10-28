"""Deployment and privilege boundaries for the staging-only renewal job."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[2]


class BudgetRenewal(unittest.TestCase):
    def resources(self, overlay):
        return list(yaml.safe_load_all(subprocess.check_output(
            ["kubectl", "kustomize", str(ROOT / "manifests/analytics-pilot" / overlay)], text=True)))

    def test_job_has_no_database_operator_or_privacy_credentials(self):
        docs = self.resources("staging-cohort")
        for d in docs:
            if d["metadata"]["name"] in ["budget", "budget-credentials", "dashboard-budget-renewal"]:
                self.assertEqual(d["metadata"]["namespace"], "dashboard-analytics-staging")
        job = next(d for d in docs if d["kind"] == "CronJob" and d["metadata"]["name"] == "dashboard-budget-renewal")
        self.assertFalse(job["spec"]["suspend"])
        self.assertIn("@sha256:064a57b908aced3b7a00e9922cbdef6a47da223d55f696e869c80dec621a3815", job["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["image"])
        self.assertEqual(job["spec"]["concurrencyPolicy"], "Forbid")
        pod = job["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        self.assertEqual(pod["serviceAccountName"], "budget")
        certificate = next(d for d in docs if d["kind"] == "Certificate" and d["metadata"]["name"] == "analytics-server")
        self.assertEqual(next(v for v in pod["volumes"] if v["name"] == "tls")["secret"]["secretName"], certificate["spec"]["secretName"])
        self.assertEqual(len(pod["containers"]), 1)
        container = pod["containers"][0]
        self.assertEqual([r["secretRef"]["name"] for r in container["envFrom"] if "secretRef" in r], ["budget-credentials"])
        self.assertEqual(container["resources"]["limits"]["memory"], "384Mi")
        sa = next(d for d in docs if d["kind"] == "ServiceAccount" and d["metadata"]["name"] == "budget")
        self.assertFalse(sa["automountServiceAccountToken"])
        self.assertEqual(sa["metadata"]["annotations"]["eks.amazonaws.com/role-arn"], "arn:aws:iam::851725225123:role/dashboard-staging-budget")
        state = next(d for d in docs if d["kind"] == "StatefulSet" and d["metadata"]["name"] == "analytics-state")
        env = state["spec"]["template"]["spec"]["containers"][0]["env"]
        self.assertEqual(next(e for e in env if e["name"] == "VALKEY_BUDGET_PASSWORD")["valueFrom"]["secretKeyRef"],
                         {"name": "budget-credentials", "key": "VALKEY_BUDGET_PASSWORD", "optional": True})
        for r in docs:
            if r["kind"] in ["RoleBinding", "ClusterRoleBinding"]:
                self.assertFalse(any(s.get("name") == "budget" for s in r.get("subjects", [])))

    def test_production_is_unchanged_and_suspended_job_does_not_alert(self):
        self.assertFalse(any(d["metadata"]["name"] == "dashboard-budget-renewal" for d in self.resources("production")))
        docs = self.resources("staging-cohort")
        rule = next(d for d in docs if d["kind"] == "PrometheusRule" and d["metadata"]["name"] == "dashboard-budget-renewal")
        expr = rule["spec"]["groups"][0]["rules"][0]["expr"]
        self.assertIn('kube_cronjob_spec_suspend{namespace="dashboard-analytics-staging",cronjob="dashboard-budget-renewal"} == 0', expr)

    @unittest.skipUnless(os.environ.get("DASHBOARD_PROMTOOL"), "Prometheus parser supplied in CI")
    def test_prometheus_accepts_the_budget_rule(self):
        docs = self.resources("staging-cohort")
        rule = next(d for d in docs if d["kind"] == "PrometheusRule" and d["metadata"]["name"] == "dashboard-budget-renewal")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "budget.yaml"
            path.write_text(yaml.safe_dump(rule["spec"]))
            subprocess.run([os.environ["DASHBOARD_PROMTOOL"], "check", "rules", str(path)], check=True, timeout=20)


if __name__ == "__main__":
    unittest.main()
