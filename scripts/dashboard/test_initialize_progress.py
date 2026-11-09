import contextlib
import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("initialize_progress", Path(__file__).with_name("initialize-progress.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
PASSWORD = "private_password_sentinel_" + "x" * 32


class PrepareProgress(unittest.TestCase):
    def run_mode(self, execute=False, account="851725225123", blocked=False, relay_only=False):
        calls = []
        def aws(*args, input=None):
            calls.append((args, input))
            if args[:2] == ("sts", "get-caller-identity"):
                return json.dumps({"Account": account})
            if args[:2] == ("secretsmanager", "get-secret-value"):
                return json.dumps({"VersionId": "original-version", "SecretString": json.dumps({"existing": "preserved"})})
            return "{}"
        def kube(ns, workload, command, payload):
            if ns == "staging":
                return "pipeline" if relay_only else "legacy"
            return "1" if blocked else "0"
        output = io.StringIO()
        with patch.object(module, "aws", side_effect=aws), patch.object(module, "kube", side_effect=kube) as live, patch.object(module.secrets, "token_urlsafe", return_value=PASSWORD), patch("sys.argv", ["prepare", *(["--execute"] if execute else []), *(["--relay-only"] if relay_only else [])]), contextlib.redirect_stdout(output):
            module.main()
        self.assertNotIn(PASSWORD, output.getvalue())
        return calls, live

    def test_preview_never_writes_or_contacts_database(self):
        calls, live = self.run_mode()
        live.assert_not_called()
        self.assertTrue(all(c[0][1] in ["get-caller-identity", "get-secret-value"] for c in calls))

    def test_existing_fields_preserved_and_secrets_use_stdin_with_version_compare(self):
        calls, live = self.run_mode(execute=True)
        writes = [c for c in calls if c[0][1] == "put-secret-value"]
        self.assertEqual(len(writes), 3)
        for args, body in writes:
            self.assertEqual(json.loads(body)["existing"], "preserved")
            self.assertNotIn(PASSWORD, str(args))
            self.assertIn("file:///dev/stdin", args)
        stages = [c[0] for c in calls if "AWSCURRENT" in c[0]]
        self.assertEqual(len(stages), 3)
        self.assertTrue(all("original-version" in c and "--remove-from-version-id" in c for c in stages))
        sql = live.call_args.args[3]
        self.assertIn("CREATE USER IF NOT EXISTS 'dashboard_progress'", sql)
        self.assertIn("REQUIRE SSL", sql)
        self.assertNotIn("ALTER USER", sql)
        self.assertNotIn("SET mode='pipeline'", sql)

    def test_refuses_credential_rotation_or_unsafe_sql_password(self):
        with self.assertRaisesRegex(RuntimeError, "refusing rotation"):
            module.credential({"uri": "mysql://other"}, "uri", "dashboard_progress", PASSWORD)
        with self.assertRaisesRegex(RuntimeError, "base64url"):
            module.credential({}, "uri", "dashboard_progress", "unsafe'password")

    def test_production_credentials_cannot_point_to_staging(self):
        values = {}
        module.credential(values, 'uri', 'dashboard_progress', PASSWORD, 'production')
        self.assertIn('dashboard-analytics-production.svc.cluster.local', values['uri'])
        with self.assertRaisesRegex(RuntimeError, 'refusing rotation'):
            module.credential(values, 'uri', 'dashboard_progress', PASSWORD, 'staging')

    def test_active_pipeline_relay_preparation_does_not_apply_schema_or_rotate_existing_roles(self):
        calls, live = self.run_mode(execute=True, relay_only=True)
        writes = [c for c in calls if c[0][1] == "put-secret-value"]
        self.assertEqual(len(writes), 2)
        self.assertTrue(all("staging/dashboard/processor" not in c[0] for c in writes))
        sql = live.call_args.args[3]
        self.assertNotIn("CREATE TABLE", sql)
        self.assertNotIn("TO 'dashboard_progress'@'%'", sql)
        self.assertNotIn("TO 'dashboard_progress_operator'@'%'", sql)
        self.assertIn("CREATE USER IF NOT EXISTS 'dashboard_progress_relay'", sql)
        self.assertEqual(sum(line.startswith("GRANT ") for line in sql.splitlines()), 5)

    def test_refuses_production_account_or_closed_privacy_gate(self):
        with self.assertRaisesRegex(RuntimeError, "Unexpected AWS account"):
            self.run_mode(execute=True, account="000000000000")
        with self.assertRaisesRegex(RuntimeError, "Privacy maintenance"):
            self.run_mode(execute=True, blocked=True)


if __name__ == "__main__":
    unittest.main()
