"""Offline environment, key-preservation and atomic secret-publication faults."""
import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from botocore.exceptions import ClientError

spec = importlib.util.spec_from_file_location("initializer", Path(__file__).with_name("initialize-secrets.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class Store:
    def __init__(self, values=None):
        self.values = copy.deepcopy(values or {})
        self.current = {key: "existing" for key in self.values}
        self.pending = {}
        self.reads = []
        self.writes = []
        self.moves = []

    def get_secret_value(self, SecretId):
        self.reads.append(SecretId)
        if SecretId not in self.values:
            raise ClientError({"Error": {"Code": "ResourceNotFoundException"}}, "GetSecretValue")
        return {"SecretString": json.dumps(self.values[SecretId]), "VersionId": self.current[SecretId]}

    def describe_secret(self, SecretId):
        current = self.current.get(SecretId)
        return {"Name": SecretId, "VersionIdsToStages": {current: ["AWSCURRENT"]} if current else {}}

    def put_secret_value(self, **args):
        self.writes.append(args)
        self.pending[(args["SecretId"], args["ClientRequestToken"])] = json.loads(args["SecretString"])
        if args["SecretId"] not in self.current:
            self.current[args["SecretId"]] = args["ClientRequestToken"]
            self.values[args["SecretId"]] = self.pending[(args["SecretId"], args["ClientRequestToken"])]
        return {"VersionId": args["ClientRequestToken"]}

    def update_secret_version_stage(self, **args):
        self.moves.append(args)
        if args["VersionStage"] == "AWSCURRENT":
            key = args["SecretId"]
            if self.current.get(key) != args.get("RemoveFromVersionId"):
                raise RuntimeError("concurrent secret update")
            self.current[key] = args["MoveToVersionId"]
            self.values[key] = self.pending[(key, args["MoveToVersionId"])]


class SecretInitialization(unittest.TestCase):
    def run_main(self, store, environment="production", execute=False):
        sts = Mock(); sts.get_caller_identity.return_value = {"Account": "851725225123"}
        session = Mock(); session.client.side_effect = lambda name: sts if name == "sts" else store
        def output(command):
            if command[0] == "aws": return json.dumps({"AccessKeyId": "owned-fixture", "SecretAccessKey": "owned-fixture-secret"}).encode()
            return json.dumps({"private": "owned-fixture-private", "public": "owned-fixture-public"}).encode()
        argv = ["initialize-secrets.py", "--environment", environment] + (["--execute"] if execute else [])
        stream = io.StringIO()
        with patch.object(module.boto3, "Session", return_value=session), patch.object(module.subprocess, "check_output", side_effect=output), \
                patch("sys.argv", argv), contextlib.redirect_stdout(stream):
            module.main()
        self.assertNotIn("fixture-private", stream.getvalue())
        self.assertNotIn("fixture-secret", stream.getvalue())

    def test_production_uses_only_new_environment_secrets_and_resource_names(self):
        store = Store(); self.run_main(store, execute=True)
        self.assertEqual(len(store.values), 11)
        self.assertTrue(all(key.startswith("production/dashboard/") for key in store.reads))
        self.assertNotIn("staging", json.dumps(store.values))
        self.assertEqual(store.values["production/dashboard/api"]["ANALYTICS_ENVIRONMENT"], "production")
        self.assertIn("production", store.values["production/dashboard/api"]["ANALYTICS_SIGNING_KEY_ID"])
        self.assertEqual(store.values["production/dashboard/collector"]["ANALYTICS_PUBLIC_KEYS_JSON"], store.values["production/dashboard/api"]["ANALYTICS_PUBLIC_KEYS_JSON"])
        self.assertTrue(all(w["VersionStages"][0].startswith("dashboard-prepared-") for w in store.writes))

    def test_preview_performs_no_writes_and_existing_keys_survive_reruns(self):
        store = Store(); self.run_main(store)
        self.assertFalse(store.writes)
        self.run_main(store, execute=True)
        saved = copy.deepcopy(store.values)
        self.run_main(store, execute=True)
        self.assertEqual(store.values, saved)

    def test_refuses_a_production_secret_containing_staging_credentials(self):
        store = Store({"production/dashboard/api": {"ANALYTICS_ENVIRONMENT": "staging", "ANALYTICS_SIGNING_PRIVATE_KEY": "owned-never-copy"}})
        with self.assertRaisesRegex(RuntimeError, "environment mismatch"):
            self.run_main(store, execute=True)
        self.assertFalse(store.writes)

    def test_staging_remains_a_separate_supported_environment(self):
        store = Store(); self.run_main(store, "staging", execute=True)
        self.assertTrue(all(key.startswith("staging/dashboard/") for key in store.values))
        self.assertNotIn("dashboard-production", json.dumps(store.values))

    def test_concurrent_current_version_change_does_not_overwrite_live_credentials(self):
        key = "production/dashboard/api"
        store = Store({key: {"credential": "newer-live-value"}})
        store.current[key] = "concurrent-newer-version"
        with self.assertRaisesRegex(RuntimeError, "concurrent secret update"):
            module.publish_version(store, key, {"credential": "stale-replacement"}, "previous-version")
        self.assertEqual(store.values[key], {"credential": "newer-live-value"})

    def test_first_version_is_already_current_and_concurrent_first_writer_is_rejected(self):
        store = Store()
        module.publish_version(store, "new", {"credential": "owned"}, None)
        self.assertFalse(any(m["VersionStage"] == "AWSCURRENT" for m in store.moves))
        with patch.object(store, "describe_secret", return_value={"VersionIdsToStages": {"other": ["AWSCURRENT"]}}):
            with self.assertRaisesRegex(RuntimeError, "Concurrent first"):
                module.publish_version(store, "concurrent", {"credential": "owned"}, None)


if __name__ == "__main__":
    unittest.main()
