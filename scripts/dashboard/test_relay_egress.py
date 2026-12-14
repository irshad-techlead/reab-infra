"""No AWS/Kubernetes calls: staging DNS rule and resource boundary tests."""
import importlib.util
import contextlib
import io
import json
from pathlib import Path
import subprocess
import unittest
import urllib.error
from unittest.mock import patch
import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("egress", ROOT / "manifests/analytics-pilot/staging-relay-egress/reconcile.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class EgressTests(unittest.TestCase):
    def test_failure_output_has_safe_codes_and_no_provider_content(self):
        secret = "https://user:password@internal/?token=secret Authorization: Bearer secret"
        cases = [
            (module.socket.gaierror(module.socket.EAI_AGAIN, secret), "dns_resolve", "DNS_TEMPORARY", True, None),
            (module.socket.gaierror(module.socket.EAI_NONAME, secret), "dns_resolve", "DNS_RESOLUTION_FAILED", False, None),
            (urllib.error.URLError(module.socket.gaierror(module.socket.EAI_AGAIN, secret)), "api_get_policy", "DNS_TEMPORARY", True, None),
            (urllib.error.URLError(TimeoutError(secret)), "api_patch_policy", "DEPENDENCY_TIMEOUT", True, None),
            (module.ssl.SSLError(secret), "tls_setup", "TLS_FAILURE", False, None),
            (ConnectionResetError(secret), "api_get_policy", "CONNECTION_FAILED", True, None),
            (ValueError("RDS_POLICY_OWNERSHIP_INVALID"), "policy_reconcile", "RDS_POLICY_OWNERSHIP_INVALID", False, None),
            (ValueError(secret), "policy_reconcile", "UNCLASSIFIED_FAILURE", False, None),
            (RuntimeError(secret), "initialization", "UNCLASSIFIED_FAILURE", False, None),
        ]
        for status, code, retryable in [(401, "API_UNAUTHORIZED", False), (403, "API_FORBIDDEN", False),
                (409, "API_CONFLICT", True), (429, "API_THROTTLED", True),
                (500, "API_SERVER_ERROR", True), (404, "API_REJECTED", False)]:
            cases.append((urllib.error.HTTPError(secret, status, secret, {"Authorization": secret}, io.BytesIO(secret.encode())),
                          "api_patch_policy", code, retryable, status))
        for error, stage, code, retryable, status in cases:
            with self.subTest(code=code, status=status):
                def failing_main():
                    return module.stage(stage, lambda: (_ for _ in ()).throw(error))
                output = io.StringIO()
                with patch.object(module, "main", side_effect=failing_main), contextlib.redirect_stdout(output):
                    self.assertEqual(module.entrypoint(), 1)
                record = json.loads(output.getvalue())
                expected = {"staging_rds_egress_refreshed": False, "stage": stage,
                            "error_code": code, "retryable": retryable}
                if status is not None: expected["http_status"] = status
                self.assertEqual(record, expected)
                self.assertNotIn("secret", output.getvalue())
                self.assertNotIn("password", output.getvalue())

    def test_entrypoint_exercises_real_request_stages_and_preserves_last_rule(self):
        # Actual main/entrypoint, mocked I/O only: GET/PATCH failures cannot erase
        # the last good rule or trigger an unbounded retry.
        for method in ["GET", "PATCH"]:
            with self.subTest(method=method):
                calls = []
                def open_request(request, timeout):
                    calls.append(request.method)
                    self.assertEqual(timeout, 8)
                    if request.method == method:
                        raise urllib.error.HTTPError("secret", 409, "secret", {}, None)
                    return contextlib.closing(io.StringIO(json.dumps(self.row())))
                opener = unittest.mock.Mock()
                opener.open.side_effect = open_request
                output = io.StringIO()
                with patch.object(module.Path, "read_text", return_value=module.NAMESPACE), \
                        patch.object(module.ssl, "create_default_context"), \
                        patch.object(module.urllib.request, "build_opener", return_value=opener), \
                        patch.object(module, "resolve", return_value=["52.1.2.3"]), \
                        contextlib.redirect_stdout(output):
                    self.assertEqual(module.entrypoint(), 1)
                self.assertEqual(json.loads(output.getvalue())["stage"], "api_get_policy" if method == "GET" else "api_patch_policy")
                self.assertEqual(calls, ["GET"] if method == "GET" else ["GET", "PATCH"])

    def test_unwrapped_failure_is_sanitized_and_success_stays_compatible(self):
        output = io.StringIO()
        with patch.object(module, "main", side_effect=RuntimeError("password=secret")), contextlib.redirect_stdout(output):
            self.assertEqual(module.entrypoint(), 1)
        self.assertEqual(json.loads(output.getvalue())["error_code"], "UNCLASSIFIED_FAILURE")
        self.assertNotIn("secret", output.getvalue())
        with patch.object(module, "main", return_value=None):
            self.assertEqual(module.entrypoint(), 0)

    def row(self):
        return {"metadata": {"name": module.POLICY, "namespace": module.NAMESPACE,
            "resourceVersion": "42", "labels": {"dashboard-policy-owner": module.OWNER}},
            "spec": {"podSelector": {"matchLabels": {"app": "relay"}},
                     "policyTypes": ["Egress"], "egress": []}}

    def test_dns_filters_and_deduplicates(self):
        with patch.object(module.socket, "getaddrinfo", return_value=[(None, None, None, None, ("52.1.2.3", 3306))] * 2):
            self.assertEqual(module.resolve(), ["52.1.2.3"])

    def test_peered_database_addresses(self):
        for address in ["172.31.11.236", "172.31.29.81", "172.31.38.222", "172.31.45.184"]:
            with patch.object(module.socket, "getaddrinfo", return_value=[(None, None, None, None, (address, 3306))]):
                self.assertEqual(module.resolve(), [address])

    def test_unexpected_dns_never_changes_policy(self):
        for address in ["127.0.0.1", "169.254.169.254", "10.0.0.1", "172.31.0.1", "172.31.16.3", "172.31.47.255", "172.31.48.4", "224.0.0.1", "0.0.0.0"]:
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
