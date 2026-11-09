"""Validate ExternalSecret status in each explicitly declared namespace."""


def verify_external_secrets(documents, load_namespace):
    expected = {
        (d["metadata"]["namespace"], d["spec"].get("target", {}).get("name", d["metadata"]["name"]))
        for d in documents if d["kind"] == "ExternalSecret"
    }
    available = {}
    for namespace in sorted({namespace for namespace, _ in expected}):
        for secret in load_namespace(namespace):
            available[(namespace, secret["spec"].get("target", {}).get("name", secret["metadata"]["name"]))] = secret
    assert expected <= available.keys() and all(
        any(c["type"] == "Ready" and c["status"] == "True"
            for c in available[target].get("status", {}).get("conditions", []))
        for target in expected
    ), "Populate and verify every scoped workload secret in its declared namespace"
