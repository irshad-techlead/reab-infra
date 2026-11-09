import unittest
from secret_readiness import verify_external_secrets


def secret(namespace, ready="True"):
    return {"kind": "ExternalSecret", "metadata": {"namespace": namespace, "name": "credentials"},
            "spec": {"target": {"name": "runtime"}},
            "status": {"conditions": [{"type": "Ready", "status": ready}]}}


class SecretReadiness(unittest.TestCase):
    def test_checks_both_namespaces_without_reading_secret_values(self):
        selected = []
        def load(namespace):
            selected.append(namespace)
            return [secret(namespace)]
        verify_external_secrets([secret("production"), secret("analytics")], load)
        self.assertEqual(selected, ["analytics", "production"])

    def test_matching_target_in_another_namespace_does_not_cover_missing_secret(self):
        with self.assertRaises(AssertionError):
            verify_external_secrets([secret("production"), secret("analytics")],
                                    lambda namespace: [secret(namespace)] if namespace == "analytics" else [])

    def test_unready_api_secret_blocks_activation(self):
        with self.assertRaises(AssertionError):
            verify_external_secrets([secret("production"), secret("analytics")],
                                    lambda namespace: [secret(namespace, "False" if namespace == "production" else "True")])


if __name__ == "__main__":
    unittest.main()
