"""No network or real secrets: exercise target fencing and credential publication."""

import importlib.util
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
import subprocess
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location(
    "outbox", Path(__file__).with_name("initialize-staging-outbox.py")
)
outbox = importlib.util.module_from_spec(spec)
spec.loader.exec_module(outbox)
HOST = "staging.fixture.eu-west-1.rds.amazonaws.com"
PASSWORD = "fake-password-for-tests-only"


class OutboxInitialization(unittest.TestCase):
    def setUp(self):
        self.store = Mock()
        self.store.get_secret_value.return_value = {
            "VersionId": "old",
            "SecretString": json.dumps({"existing": "preserved"}),
        }
        self.store.put_secret_value.return_value = {"VersionId": "candidate"}
        self.sts = Mock()
        self.sts.get_caller_identity.return_value = {"Account": outbox.ACCOUNT}
        self.rds = Mock()
        self.rds.describe_db_instances.return_value = {
            "DBInstances": [{"Endpoint": {"Address": HOST}}]
        }
        self.session = Mock()
        self.session.client.side_effect = {
            "sts": self.sts,
            "rds": self.rds,
            "secretsmanager": self.store,
        }.__getitem__
        self.inputs = []
        self.exists = False

    def output(self, command):
        if command[0] == "aws":
            return json.dumps(
                {"AccessKeyId": "fake-access", "SecretAccessKey": "fake-secret"}
            )
        self.assertIn(outbox.CONTEXT, command)
        self.assertIn("dashboard-analytics-staging", command)
        if "deployment" in command:
            return json.dumps(
                {
                    "spec": {
                        "template": {
                            "spec": {
                                "volumes": [
                                    {
                                        "name": "rds-ca",
                                        "configMap": {"name": "public-ca"},
                                    }
                                ]
                            }
                        }
                    }
                }
            )
        return json.dumps({"data": {"rds-ca.pem": "public-ca-fixture"}})

    def sql(self, command, **kwargs):
        self.assertIn("staging", command)
        self.assertNotIn(PASSWORD, " ".join(command))
        payload = json.loads(kwargs["input"])
        self.inputs.append(payload)
        self.assertEqual(payload["host"], HOST)
        if payload["mode"] == "inspect":
            value = {"database": "flightcontrol", "user_exists": self.exists}
        else:
            value = {"tls": True, "outbox_only": True, "unrelated_read_denied": True}
        return SimpleNamespace(returncode=0, stdout=json.dumps(value))

    def run_main(self, execute=True):
        captured = io.StringIO()
        with patch.object(
            outbox.boto3, "Session", return_value=self.session
        ), patch.object(
            outbox.subprocess, "check_output", side_effect=self.output
        ), patch.object(
            outbox.subprocess, "run", side_effect=self.sql
        ), patch.object(
            outbox.secrets, "token_urlsafe", return_value=PASSWORD
        ), patch(
            "sys.argv", ["initializer"] + (["--execute"] if execute else [])
        ), patch(
            "sys.stdout", captured
        ):
            outbox.main()
        self.assertNotIn(PASSWORD, captured.getvalue())
        return json.loads(captured.getvalue())

    def test_dry_run_has_no_credential_or_sql_write(self):
        self.assertTrue(self.run_main(False)["dry_run"])
        self.store.put_secret_value.assert_not_called()
        self.assertEqual([p["mode"] for p in self.inputs], ["inspect"])

    def test_publish_preserves_fields_and_compares_current_version(self):
        self.assertTrue(self.run_main()["staging_outbox_identity_ready"])
        self.rds.describe_db_instances.assert_called_once_with(
            DBInstanceIdentifier="staging"
        )
        candidate = self.store.put_secret_value.call_args.kwargs
        self.assertEqual(json.loads(candidate["SecretString"])["existing"], "preserved")
        self.assertNotIn("AWSCURRENT", candidate["VersionStages"])
        move = self.store.update_secret_version_stage.call_args_list[0].kwargs
        self.assertEqual(move["RemoveFromVersionId"], "old")
        self.assertEqual(move["MoveToVersionId"], "candidate")
        self.assertEqual(self.inputs[-1]["password"], PASSWORD)

    def test_concurrent_secret_update_aborts_before_provisioning(self):
        self.store.update_secret_version_stage.side_effect = [
            RuntimeError("version conflict"),
            None,
        ]
        with self.assertRaisesRegex(RuntimeError, "version conflict"):
            self.run_main()
        self.assertEqual([p["mode"] for p in self.inputs], ["inspect"])
        cleanup = self.store.update_secret_version_stage.call_args_list[-1].kwargs
        self.assertEqual(cleanup["RemoveFromVersionId"], "candidate")
        self.assertNotEqual(cleanup["VersionStage"], "AWSCURRENT")

    def test_existing_managed_password_is_reused_without_rotation(self):
        self.exists = True
        values = {
            outbox.FIELD: f"mysql://{outbox.USERNAME}:{PASSWORD}@{HOST}:3306/flightcontrol"
        }
        self.store.get_secret_value.return_value["SecretString"] = json.dumps(values)
        self.run_main()
        self.store.put_secret_value.assert_not_called()
        self.assertEqual(self.inputs[-1]["password"], PASSWORD)

    def test_unmanaged_existing_identity_is_never_adopted(self):
        self.exists = True
        with self.assertRaisesRegex(RuntimeError, "no matching managed credential"):
            self.run_main()
        self.store.put_secret_value.assert_not_called()

    def test_wrong_aws_account_is_rejected_before_database_lookup(self):
        self.sts.get_caller_identity.return_value = {"Account": "unrelated"}
        with self.assertRaisesRegex(RuntimeError, "Unexpected AWS account"):
            self.run_main()
        self.rds.describe_db_instances.assert_not_called()

    def test_wrong_existing_database_target_is_never_replaced(self):
        self.store.get_secret_value.return_value["SecretString"] = json.dumps(
            {outbox.FIELD: "mysql://wrong:fake@production.invalid:3306/flightcontrol"}
        )
        with self.assertRaisesRegex(RuntimeError, "refusing rotation"):
            self.run_main()
        self.store.put_secret_value.assert_not_called()
        self.assertEqual(len(self.inputs), 1)


class InterruptedSqlInitialization(unittest.TestCase):
    def probe(self, auth_fails=False):
        # Execute the actual embedded SQL operator against a fake driver. The
        # stored password must authenticate before any missing grant is added.
        driver = r"""
const Module=require('module'), original=Module._load, steps=[];
process.on('exit',()=>console.log(JSON.stringify({steps})));
let granted=false;
const usage="GRANT USAGE ON *.* TO `dashboard_staging_outbox`@`%` REQUIRE SSL";
const scoped="GRANT SELECT, UPDATE, DELETE ON `flightcontrol`.`analytics_domain_outbox` TO `dashboard_staging_outbox`@`%`";
const admin={end:async()=>{},query:async(q)=>{
 if(q.includes('information_schema.tables')) return [[{n:1}]];
 if(q.includes('mysql.user'))return [[{n:1}]];
 if(q.startsWith('SHOW GRANTS'))return [[{grant:usage},...(granted?[{grant:scoped}]:[])]];
 if(q.startsWith('GRANT ')){steps.push('grant');granted=true;return [[]];}
 throw Error('Unexpected admin query');
}};
const runtime={end:async()=>{},query:async(q)=>{
 if(q.startsWith('SHOW STATUS'))return [[{Value:'TLS-fixture'}]];
 if(q.includes('FROM users')){const e=Error();e.errno=1142;throw e;}
 return [[]];
}};
Module._load=function(name,...args){
 if(name==='mysql2/promise')return {createConnection:async(o)=>{
  if(o.user==='fixture-admin')return admin;
  if(process.env.FIXTURE_AUTH_FAIL==='1')throw Error('Credential mismatch');
  steps.push('authenticated');return runtime;
 }};
 return original.call(this,name,...args);
};
"""
        result = subprocess.run(
            ["node", "-e", driver + outbox.SQL],
            input=json.dumps(
                {
                    "host": HOST,
                    "username": outbox.USERNAME,
                    "password": PASSWORD,
                    "mode": "provision",
                    "ca": "fake-public-ca",
                }
            ),
            text=True,
            capture_output=True,
            env={
                **os.environ,
                "DB_DATABASE": "flightcontrol",
                "DB_USERNAME": "fixture-admin",
                "FIXTURE_AUTH_FAIL": "1" if auth_fails else "0",
            },
        )
        steps = json.loads(result.stdout.strip().splitlines()[-1])["steps"]
        return result.returncode, steps

    def test_mismatched_stored_password_gets_no_resumed_grant(self):
        code, steps = self.probe(auth_fails=True)
        self.assertEqual(code, 1)
        self.assertEqual(steps, [])

    def test_matching_stored_password_authenticates_before_resumed_grant(self):
        code, steps = self.probe()
        self.assertEqual(code, 0)
        self.assertEqual(steps, ["authenticated", "grant"])


if __name__ == "__main__":
    unittest.main()
