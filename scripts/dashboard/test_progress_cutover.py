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

    def test_production_requires_digest_and_dedicated_tls_identity(self):
        prod = deployment()
        prod["spec"]["template"]["spec"]["containers"][0]["image"] = IMAGE.replace('staging-', 'main-') + '@' + DIGEST
        job = operator.manifest(prod, 'seed', 'production')
        self.assertEqual(job['metadata']['namespace'], 'production')
        pod = job['spec']['template']['spec']; container = pod['containers'][0]
        env = {e['name']:e for e in container['env']}
        self.assertEqual(env['DB_USERNAME']['value'], 'dashboard_progress_cutover')
        self.assertEqual(env['DB_PASSWORD']['valueFrom']['secretKeyRef']['name'], 'progress-cutover-credentials')
        self.assertEqual(env['DASHBOARD_PRODUCTION_PROGRESS_CUTOVER_ENABLED']['value'], 'true')
        self.assertEqual(env['PROGRESS_BRIDGE_IMAGE']['value'], IMAGE.split(':staging-')[0] + '@' + DIGEST)
        self.assertTrue(any(v['name']=='source-ca' for v in pod['volumes']))
        prod['spec']['template']['spec']['containers'][0]['image'] = prod['spec']['template']['spec']['containers'][0]['image'].split('@')[0]
        with self.assertRaises(ValueError): operator.manifest(prod, 'fence', 'production')

    def test_production_network_reconciles_only_verified_host_addresses_as_host_routes(self):
        policy = {'metadata': {'annotations': {'analytics.reab.com/source-host': 'production.c78qaw6caikt.eu-west-1.rds.amazonaws.com'}},
                  'spec': {'podSelector': {'matchLabels': {'app': 'dashboard-progress-cutover'}},
                           'egress': [{'to':[{'namespaceSelector':{'matchLabels':{'purpose':'private'}}}], 'ports':[{'port':3306}]},
                                      {'to':[{'ipBlock':{'cidr':'52.1.1.1/32'}}], 'ports':[{'port':3306}]}]}}
        calls=[]
        def run(*args):
            calls.append(args)
            return json.dumps(['52.2.2.2']) if 'exec' in args else ''
        with patch.object(operator,'resource',return_value=policy), patch.object(operator,'k',side_effect=run):
            operator.prepare_production_network()
        rules=json.loads(calls[-1][-1])[0]['value']
        self.assertEqual(rules[0],policy['spec']['egress'][0])
        self.assertEqual(rules[-1],{'to':[{'ipBlock':{'cidr':'52.2.2.2/32'}}], 'ports':[{'protocol':'TCP','port':3306}]})
        with patch.object(operator,'resource',return_value=policy), patch.object(operator,'k',return_value='["127.0.0.1"]') as live:
            with self.assertRaises(ValueError): operator.prepare_production_network()
            self.assertEqual(live.call_count,1)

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
