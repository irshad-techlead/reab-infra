"""Render the actual off configuration; fault-inject cloud inventory and budget evidence."""
import copy
import datetime as dt
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("preflight", ROOT / "scripts/dashboard/production_preflight.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ProductionPreparation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = json.loads((module.PREP / "release.json").read_text())
        cls.docs = list(yaml.safe_load_all(subprocess.check_output(["kubectl", "kustomize", str(module.PREP)], text=True)))
        cls.api = list(yaml.safe_load_all((ROOT / "manifests/analytics-pilot/routing/core-api-production.yaml.example").read_text()))

    def test_candidate_is_offline_disabled_and_not_in_live_flux(self):
        module.validate(self.plan, self.docs, self.api)
        for path in (ROOT / "manifests/clusters").rglob("*.yaml"):
            self.assertNotIn("production-preparation", path.read_text())
        for path in (ROOT / "manifests/apps/production").rglob("kustomization.yaml"):
            self.assertNotIn("core-api-production.yaml.example", path.read_text())

    def test_rejects_unbounded_cohort_activated_workload_or_staging_secret(self):
        plan = copy.deepcopy(self.plan); plan["cohort"]["actor_ids"] = ["*"]
        with self.assertRaisesRegex(ValueError, "EXPLICIT_COHORT_REQUIRED"): module.validate(plan, self.docs, self.api)
        docs = copy.deepcopy(self.docs)
        next(d for d in docs if d["kind"] == "Deployment")["spec"]["replicas"] = 1
        with self.assertRaisesRegex(ValueError, "WORKLOADS_MUST_REMAIN_OFF"): module.validate(self.plan, docs, self.api)
        docs = copy.deepcopy(self.docs)
        next(d for d in docs if d["kind"] == "ExternalSecret")["spec"]["dataFrom"][0]["extract"]["key"] = "staging/dashboard/collector"
        with self.assertRaisesRegex(ValueError, "PRODUCTION_SECRETS_ONLY"): module.validate(self.plan, docs, self.api)

    def test_core_patch_cannot_enable_telemetry_through_secret_precedence(self):
        api = copy.deepcopy(self.api)
        env = api[0]["spec"]["template"]["spec"]["containers"][0]["env"]
        next(e for e in env if e["name"] == "ANALYTICS_COLLECTION_ENABLED")["value"] = "true"
        with self.assertRaisesRegex(ValueError, "API_MUST_REMAIN_OFF"): module.validate(self.plan, self.docs, api)

    def test_wrong_cloud_account_stops_before_other_inventory(self):
        with patch.object(module, "aws", return_value={"Account": "unrelated"}) as aws:
            with self.assertRaisesRegex(ValueError, "WRONG_AWS_ACCOUNT"): module.inventory()
            self.assertEqual(aws.call_count, 1)

    def test_cloud_mutations_and_secret_value_reads_are_impossible(self):
        for service, operation in [("sns", "publish"), ("secretsmanager", "get-secret-value"), ("sqs", "purge-queue"), ("eks", "delete-nodegroup")]:
            with patch.object(module, "read_json") as run:
                with self.assertRaisesRegex(ValueError, "READ_ONLY_OPERATION_REQUIRED"): module.aws(service, operation)
                run.assert_not_called()

    def test_empty_sqs_cli_inventory_is_missing_not_successful_activation(self):
        with patch.object(module.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "")):
            self.assertEqual(module.aws("sqs", "list-queues"), {})
            with self.assertRaisesRegex(ValueError, "READ_ONLY_DEPENDENCY_TIMEOUT_OR_FORMAT"):
                module.read_json(["kubectl", "get", "namespaces"])

    def test_inventory_does_not_confuse_staging_or_pending_email_with_production(self):
        def response(service, operation, *args):
            if service == "sts": return {"Account": module.ACCOUNT}
            if service == "eks": return {"nodegroups": ["dashboard-staging"]}
            if service == "sqs": return {"QueueUrls": []}
            if operation == "list-secrets": return {"SecretList": [{"Name": "production/dashboard/api"}]}
            if operation == "describe-secret": return {"VersionIdsToStages": {}}
            if operation == "list-topics": return {"Topics": [{"TopicArn": module.TOPIC}]}
            if service == "sns": return {"Subscriptions": [{"Protocol": "email", "Endpoint": "mhamzariaz07@gmail.com", "SubscriptionArn": "PendingConfirmation"}]}
            if service == "ec2": return {"VpcEndpoints": [{"State": "available"}]}
            self.fail("Unexpected inventory operation")
        with patch.object(module, "aws", side_effect=response), \
                patch.object(module.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, f"arn:aws:eks:{module.REGION}:{module.ACCOUNT}:cluster/reab\n")), \
                patch.object(module, "read_json", return_value={"items": []}):
            report = module.inventory()
        self.assertEqual(report["current_production_secret_count"], 0)
        self.assertFalse(report["production_email_confirmed"])
        self.assertIn("STAGING_USES_SINGLE_NODE_BUDGET", report["blockers"])
        self.assertIn("PRODUCTION_SECRET_VERSIONS_INCOMPLETE", report["blockers"])
        self.assertIn("PRODUCTION_ANALYTICS_NAMESPACE_ABSENT", report["blockers"])

    def test_budget_fails_closed_on_stale_wrong_scope_and_combined_overrun(self):
        now = dt.datetime(2026, 11, 3, tzinfo=dt.timezone.utc); ms = int(now.timestamp()*1000)
        provider = {"observed_ms": ms, "forecast_nanousd": 70000000000, "evidence_sha256": "a"*64}
        base = {"version": 1, "environment": "production", "month": "2026-11", "checked_ms": ms,
                "expires_ms": ms+43200000, "aws": dict(provider), "byteplus": dict(provider),
                "tax_and_recovery_reserve_nanousd": 10000000000, "ledger_at_reconcile_nanousd": 0}
        cases = [(base, True)]
        for field, value in [("environment", "staging"), ("checked_ms", ms-90000000), ("expires_ms", ms),
                ("month", "2026-10"), ("tax_and_recovery_reserve_nanousd", 40000000000),
                ("tax_and_recovery_reserve_nanousd", -1), ("ledger_at_reconcile_nanousd", True), ("version", True), ("unexpected", "secret")]:
            row = copy.deepcopy(base); row[field] = value; cases.append((row, False))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "budget.json"
            for row, valid in cases:
                path.write_text(json.dumps(row))
                self.assertEqual(module.budget_status(path, now)["valid"], valid)
        self.assertFalse(module.budget_status(None)["valid"])


if __name__ == "__main__":
    unittest.main()
