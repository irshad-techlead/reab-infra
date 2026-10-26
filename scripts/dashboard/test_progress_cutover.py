import copy
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("progress_operator", Path(__file__).with_name("progress-cutover.py"))
operator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(operator)
IMAGE = "851725225123.dkr.ecr.eu-west-1.amazonaws.com/reab-backend:staging-" + "a" * 40
DIGEST = "sha256:" + "b" * 64


def deployment():
    return {"spec": {"replicas": 1, "template": {"spec": {
        "containers": [{"name": "backend", "image": IMAGE, "env": [],
            "volumeMounts": [{"name": "dashboard-ca", "mountPath": "/etc/analytics-tls", "readOnly": True}]}],
        "volumes": [{"name": "dashboard-ca", "configMap": {"name": "public-ca"}}]}}}}


class ProgressOperatorTests(unittest.TestCase):
    def test_operator_is_private_tokenless_bounded_and_excluded_from_api_service(self):
        job = operator.manifest(deployment(), "seed")
        pod = job["spec"]["template"]["spec"]
        self.assertFalse(pod["automountServiceAccountToken"])
        self.assertEqual(job["metadata"]["namespace"], "staging")
        self.assertEqual(job["spec"]["activeDeadlineSeconds"], 60)
        self.assertNotEqual(job["spec"]["template"]["metadata"]["labels"]["app"], "backend")
        container = pod["containers"][0]
        self.assertTrue(container["securityContext"]["readOnlyRootFilesystem"])
        self.assertNotIn("envFrom", container)
        self.assertNotIn("BYTE_PLUS", json.dumps(container["env"]))
        self.assertEqual(container["resources"]["limits"]["memory"], "256Mi")

    def test_production_or_unpinned_image_cannot_be_rendered(self):
        bad = deployment()
        bad["spec"]["template"]["spec"]["containers"][0]["image"] = IMAGE.replace("staging-", "production-")
        with self.assertRaises(ValueError):
            operator.manifest(bad, "activate")

    def runtime(self, bad_role=None):
        def run(*args):
            if "pods" not in args:
                return ""
            role = args[args.index("-l")+1].split("=")[1]
            digest = DIGEST if role != bad_role else "sha256:" + "c"*64
            return json.dumps({"items": [{"metadata": {"name": role+"-owned"},
                "spec": {"containers": [{"name": role, "image": IMAGE if role == "backend" else IMAGE.split(":staging-")[0]+"@"+digest}]},
                "status": {"phase": "Running", "containerStatuses": [{"name": role,
                    "imageID": IMAGE.split(":staging-")[0]+"@"+digest, "ready": role != "collector", "state": {"running": {}}}]}}]})
        return run

    def test_requires_all_api_and_collection_images_to_match_before_fencing(self):
        # A nonempty running timestamp is the container process evidence.
        def run(*args):
            result = self.runtime()(*args)
            return result.replace('"running": {}', '"running": {"startedAt": "2026-10-26T00:00:00Z"}')
        with patch.object(operator, "resource", return_value=deployment()), patch.object(operator, "k", side_effect=run):
            operator.verify_runtime(deployment(), "fence")
        def bad(*args):
            result = self.runtime("processor")(*args)
            return result.replace('"running": {}', '"running": {"startedAt": "2026-10-26T00:00:00Z"}')
        with patch.object(operator, "resource", return_value=deployment()), patch.object(operator, "k", side_effect=bad):
            with self.assertRaises(ValueError):
                operator.verify_runtime(deployment(), "fence")


if __name__ == "__main__":
    unittest.main()
