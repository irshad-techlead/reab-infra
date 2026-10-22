"""No AWS/Kubernetes calls: staging DNS rule and resource boundary tests."""
import importlib.util
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("egress", ROOT / "manifests/analytics-pilot/staging-relay-egress/reconcile.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class EgressTests(unittest.TestCase):
    def row(self):
        return {"metadata": {"name": module.POLICY, "namespace": module.NAMESPACE,
            "resourceVersion": "42", "labels": {"dashboard-policy-owner": module.OWNER}},
            "spec": {"podSelector": {"matchLabels": {"app": "relay"}},
                     "policyTypes": ["Egress"], "egress": []}}

    def test_dns_filters_and_deduplicates(self):
        with patch.object(module.socket, "getaddrinfo", return_value=[(None, None, None, None, ("52.1.2.3", 3306))] * 2):
            self.assertEqual(module.resolve(), ["52.1.2.3"])

    def test_unexpected_dns_never_changes_policy(self):
        for address in ["127.0.0.1", "169.254.169.254", "10.0.0.1", "172.31.0.1", "0.0.0.0"]:
            with patch.object(module.socket, "getaddrinfo", return_value=[(None, None, None, None, (address, 3306))]):
                with self.assertRaises(ValueError):
                    module.resolve()
        with patch.object(module.socket, "getaddrinfo", side_effect=module.socket.gaierror):
            with self.assertRaises(module.socket.gaierror):
                module.resolve()

    def test_changed_address_replaces_rule_and_fences_version(self):
        calls = []
        def request(method, data=None):
            calls.append((method, data))
            return self.row()
        self.assertTrue(module.reconcile(request, ["52.1.2.3"]))
        ops = calls[-1][1]
        self.assertEqual(ops[0], {"op": "test", "path": "/metadata/resourceVersion", "value": "42"})
        self.assertEqual(ops[1]["value"], [{"to": [{"ipBlock": {"cidr": "52.1.2.3/32"}}], "ports": [{"protocol": "TCP", "port": 3306}]}])

    def test_same_address_does_not_write(self):
        row = self.row()
        row["spec"]["egress"] = [{"to": [{"ipBlock": {"cidr": "52.1.2.3/32"}}], "ports": [{"protocol": "TCP", "port": 3306}]}]
        calls = []
        self.assertFalse(module.reconcile(lambda *args: calls.append(args) or row, ["52.1.2.3"]))
        self.assertEqual(len(calls), 1)

    def test_refuses_unowned_or_wrong_selector(self):
        for field, value in [("namespace", "production"), ("name", "other"), ("labels", {})]:
            row = self.row(); row["metadata"][field] = value
            with self.assertRaises(ValueError):
                module.reconcile(lambda *args: row, ["52.1.2.3"])
        row = self.row(); row["spec"]["podSelector"] = {}
        with self.assertRaises(ValueError):
            module.reconcile(lambda *args: row, ["52.1.2.3"])

    def test_conflict_propagates_without_retry_overwrite(self):
        calls = []
        def request(method, data=None):
            calls.append(method)
            if method == "PATCH": raise RuntimeError("conflict")
            return self.row()
        with self.assertRaises(RuntimeError): module.reconcile(request, ["52.1.2.3"])
        self.assertEqual(calls, ["GET", "PATCH"])

    def test_rendered_resources_are_staging_only_and_least_privilege(self):
        def render(env):
            return list(yaml.safe_load_all(subprocess.check_output(["kubectl", "kustomize", str(ROOT / "manifests/analytics-pilot" / env)], text=True)))
        docs = render("staging-validation")
        cron = next(d for d in docs if d["kind"] == "CronJob" and d["metadata"]["name"] == "relay-rds-egress")
        self.assertEqual(cron["metadata"]["namespace"], module.NAMESPACE)
        self.assertFalse(cron["spec"]["suspend"])
        pod = cron["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        self.assertNotIn("eks.amazonaws.com/role-arn", str(next(d for d in docs if d["kind"] == "ServiceAccount" and d["metadata"]["name"] == "relay-rds-egress")))
        self.assertNotIn("secret", str(pod).lower())
        self.assertIn("@sha256:", pod["containers"][0]["image"])
        self.assertEqual(pod["nodeSelector"]["analytics-environment"], "staging")
        role = next(d for d in docs if d["kind"] == "Role" and d["metadata"]["name"] == "relay-rds-egress")
        self.assertEqual(role["rules"], [{"apiGroups": ["networking.k8s.io"], "resources": ["networkpolicies"], "resourceNames": [module.POLICY], "verbs": ["get", "patch"]}])
        for environment in ["staging", "production"]:
            self.assertFalse(any(d["metadata"]["name"] == "relay-rds-egress" for d in render(environment)))


if __name__ == "__main__":
    unittest.main()
