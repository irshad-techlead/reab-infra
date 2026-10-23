import contextlib
import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("dashboard_reads", Path(__file__).with_name("initialize-dashboard-reads.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class PrepareDashboardReads(unittest.TestCase):
    def run_mode(self, execute=False, conflict=False, blocked=False, account="851725225123"):
        calls = []
        def aws(*args, input=None):
            calls.append((args, input))
            if args[:2] == ("sts", "get-caller-identity"):
                return json.dumps({"Account": account})
            if args[:2] == ("secretsmanager", "get-secret-value"):
                payload = {"existing": "preserved"} if args[-1].endswith("/api") else {"ANALYTICS_READER_PASSWORD": "private_reader_sentinel"}
                if conflict and args[-1].endswith("/api"):
                    payload["ANALYTICS_CLICKHOUSE_READER_PASSWORD"] = "conflicting_sentinel"
                return json.dumps({"VersionId": "original-version", "SecretString": json.dumps(payload)})
            return "{}"
        output = io.StringIO()
        with patch.object(module, "apply_view") as view, patch.object(module, "aws", side_effect=aws), patch.object(module, "kube_exec", side_effect=lambda *a: "1" if blocked else "0") as kube, patch("sys.argv", ["prepare", *(["--execute"] if execute else [])]), contextlib.redirect_stdout(output):
            module.main()
        self.assertNotIn("private_reader_sentinel", output.getvalue())
        if execute: view.assert_called_once()
        else: view.assert_not_called()
        return calls, kube

    def test_preview_has_no_mutations(self):
        calls, kube = self.run_mode()
        self.assertTrue(all(args[1] in ("get-caller-identity", "get-secret-value") for args, _ in calls))
        kube.assert_not_called()

    def test_copies_only_reader_credential_and_compares_current_version(self):
        calls, kube = self.run_mode(execute=True)
        args, body = next(c for c in calls if c[0][:2] == ("secretsmanager", "put-secret-value"))
        self.assertEqual(json.loads(body), {"existing": "preserved", "ANALYTICS_CLICKHOUSE_READER_PASSWORD": "private_reader_sentinel"})
        self.assertNotIn("private_reader_sentinel", str(args))
        self.assertIn("file:///dev/stdin", args)
        stage = next(c[0] for c in calls if "AWSCURRENT" in c[0])
        self.assertIn("original-version", stage)
        self.assertIn("--remove-from-version-id", stage)
        self.assertEqual(kube.call_count, 2)
        schema = kube.call_args_list[1].args[2]
        self.assertIn("CREATE TABLE IF NOT EXISTS dashboard_section_subscriptions", schema)
        self.assertIn("GRANT SELECT,INSERT,UPDATE,DELETE ON dashboard.dashboard_section_subscriptions TO 'dashboard_runtime'", schema)
        self.assertIn("GRANT DELETE ON dashboard.dashboard_section_subscriptions TO 'dashboard_privacy'", schema)

    def test_refuses_existing_credential_rotation(self):
        with self.assertRaisesRegex(RuntimeError, "refusing rotation"):
            self.run_mode(execute=True, conflict=True)

    def test_refuses_other_account_and_blocked_privacy_gate(self):
        with self.assertRaisesRegex(RuntimeError, "Unexpected AWS account"):
            self.run_mode(execute=True, account="000000000000")
        with self.assertRaisesRegex(RuntimeError, "Privacy maintenance"):
            self.run_mode(execute=True, blocked=True)


if __name__ == "__main__":
    unittest.main()
