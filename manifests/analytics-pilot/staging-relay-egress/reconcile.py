"""Refresh one staging relay egress rule from the fixed RDS hostname.

No database/AWS credentials. DNS failure retains the last successful rule;
outbox retries wait for the next successful one-minute reconciliation.
"""
import ipaddress
import json
import os
from pathlib import Path
import socket
import ssl
import urllib.request

NAMESPACE = "dashboard-analytics-staging"
HOSTNAME = "staging.c78qaw6caikt.eu-west-1.rds.amazonaws.com"
POLICY = "relay-staging-rds"
OWNER = "dashboard-staging-rds-dns"


def resolve():
    values = sorted({r[4][0] for r in socket.getaddrinfo(
        HOSTNAME, 3306, socket.AF_INET, socket.SOCK_STREAM)})
    if not 1 <= len(values) <= 4:
        raise ValueError("RDS_DNS_INVALID")
    # This overlay supports the existing public staging endpoint only. Never
    # turn an unexpected DNS answer into access to private services/metadata.
    if any(not ipaddress.ip_address(v).is_global for v in values):
        raise ValueError("RDS_DNS_INVALID")
    return values


def reconcile(request, addresses):
    row = request("GET")
    spec = row["spec"]
    if (row["metadata"]["namespace"] != NAMESPACE
            or row["metadata"]["name"] != POLICY
            or row["metadata"].get("labels", {}).get("dashboard-policy-owner") != OWNER
            or spec.get("podSelector") != {"matchLabels": {"app": "relay"}}
            or spec.get("policyTypes") != ["Egress"]):
        raise ValueError("RDS_POLICY_OWNERSHIP_INVALID")
    egress = [{"to": [{"ipBlock": {"cidr": v + "/32"}} for v in addresses],
               "ports": [{"protocol": "TCP", "port": 3306}]}]
    if spec.get("egress", []) == egress:
        return False
    request("PATCH", [
        {"op": "test", "path": "/metadata/resourceVersion",
         "value": row["metadata"]["resourceVersion"]},
        {"op": "add", "path": "/spec/egress", "value": egress},
    ])
    return True


def main():
    base = Path("/var/run/secrets/kubernetes.io/serviceaccount")
    if (base / "namespace").read_text().strip() != NAMESPACE:
        raise ValueError("STAGING_NAMESPACE_REQUIRED")
    context = ssl.create_default_context(cafile=str(base / "ca.crt"))
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context))
    path = ("https://kubernetes.default.svc/apis/networking.k8s.io/v1/namespaces/"
            + NAMESPACE + "/networkpolicies/" + POLICY)

    def request(method, data=None):
        headers = {"Authorization": "Bearer " + (base / "token").read_text().strip()}
        if data is not None:
            headers["Content-Type"] = "application/json-patch+json"
        req = urllib.request.Request(path, method=method, headers=headers,
            data=json.dumps(data).encode() if data is not None else None)
        with opener.open(req, timeout=8) as response:
            return json.load(response)

    addresses = resolve()
    changed = reconcile(request, addresses)
    print(json.dumps({"staging_rds_egress_refreshed": True,
                      "address_count": len(addresses), "changed": changed}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # Never log projected tokens, HTTP headers or provider response bodies.
        print('{"staging_rds_egress_refreshed":false}')
        raise SystemExit(1)
