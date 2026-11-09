"""Offline authorization boundary checks; no SDK, keys or cloud access needed."""

import ast
from pathlib import Path
import unittest

source = ast.parse(Path(__file__).with_name("byteplus-identities.py").read_text())
# Evaluate only pure policy constructors, not the operator's cloud entrypoint.
nodes = [
    node
    for node in source.body
    if isinstance(node, ast.FunctionDef) and node.name in {"allow", "policies"}
]
scope = {
    "EVENTS": "reab-dashboard-staging-events",
    "COVERS": "reab-dashboard-staging-covers",
}
exec(compile(ast.Module(body=nodes, type_ignores=[]), "policies", "exec"), scope)


class Policies(unittest.TestCase):
    def setUp(self):
        self.policies = scope["policies"]()

    def actions(self, role):
        return {
            action
            for row in self.policies[role]["Statement"]
            for action in row["Action"]
        }

    def test_retention_cannot_write_or_touch_privacy_controls(self):
        self.assertEqual(
            self.actions("retention"),
            {
                "tos:GetBucketACL",
                "tos:GetBucketPolicy",
                "tos:GetBucketVersioning",
                "tos:GetLifecycleConfiguration",
                "tos:ListBucket",
                "tos:GetObject",
                "tos:DeleteObject",
            },
        )
        self.assertNotIn("control/", str(self.policies["retention"]))
        for row in self.policies["retention"]["Statement"]:
            if "tos:DeleteObject" in row["Action"]:
                self.assertEqual(
                    row["Resource"],
                    ["trn:tos:::reab-dashboard-staging-events/events/*"],
                )

    def test_budget_can_only_read_billing_and_publish_its_audit(self):
        self.assertEqual(self.actions("budget"), {"billing:ListBillOverviewByProd", "tos:GetBucketACL", "tos:GetBucketPolicy", "tos:GetObject", "tos:PutObject"})
        for row in self.policies["budget"]["Statement"]:
            if "tos:PutObject" in row["Action"]:
                self.assertEqual(row["Resource"], ["trn:tos:::reab-dashboard-staging-events/control/budgets/*"])
        for forbidden in ["tos:DeleteObject", "iam:*", "billing:PayOrder"]:
            self.assertNotIn(forbidden, self.actions("budget"))

    def test_ingestion_and_processing_cannot_erase_or_mutate_controls(self):
        for role in ["collector", "relay", "processor"]:
            self.assertNotIn("tos:DeleteObject", self.actions(role))
            for row in self.policies[role]["Statement"]:
                if "tos:PutObject" in row["Action"]:
                    self.assertTrue(
                        all("/events/" in value for value in row["Resource"])
                    )
        self.assertIn("control/redactions/*", str(self.policies["processor"]))

    def test_privacy_deletes_only_raw_events_and_retains_replay_controls(self):
        for row in self.policies["privacy"]["Statement"]:
            self.assertTrue(all(value != "*" for value in row["Resource"]))
            if "tos:DeleteObject" in row["Action"]:
                self.assertEqual(
                    row["Resource"],
                    ["trn:tos:::reab-dashboard-staging-events/events/*"],
                )
        self.assertIn("control/budgets/*", str(self.policies["privacy"]))
        self.assertNotIn("retention", scope["policies"](False))

    def test_production_policies_cannot_access_staging_or_media_resources(self):
        previous = (scope["EVENTS"], scope["COVERS"])
        try:
            scope["EVENTS"], scope["COVERS"] = "reab-dashboard-production-events", "reab-dashboard-production-covers"
            policies = scope["policies"]()
            self.assertNotIn("staging", str(policies))
            for role in ["collector", "processor", "relay", "privacy", "retention", "covers"]:
                for row in policies[role]["Statement"]:
                    self.assertTrue(all("reab-dashboard-production-" in value for value in row["Resource"]))
        finally:
            scope["EVENTS"], scope["COVERS"] = previous


if __name__ == "__main__":
    unittest.main()
