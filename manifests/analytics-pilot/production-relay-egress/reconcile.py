"""Refresh one environment-scoped relay egress rule from the fixed RDS hostname.

No database/AWS credentials. DNS failure retains the last successful rule;
outbox retries wait for the next successful one-minute reconciliation.
"""
import ipaddress
import json
import os
from pathlib import Path
import socket
import ssl
import urllib.error
import urllib.request

ENVIRONMENT = os.environ.get("DASHBOARD_RDS_ENVIRONMENT", "staging")
TARGETS = {
    "staging": ("dashboard-analytics-staging", "staging.c78qaw6caikt.eu-west-1.rds.amazonaws.com", "relay-staging-rds", "dashboard-staging-rds-dns"),
    "production": ("dashboard-analytics-production", "production.c78qaw6caikt.eu-west-1.rds.amazonaws.com", "relay-production-rds", "dashboard-production-rds-dns"),
}
NAMESPACE, HOSTNAME, POLICY, OWNER = TARGETS.get(ENVIRONMENT, TARGETS["staging"])
RESULT_FIELD = f"{ENVIRONMENT}_rds_egress_refreshed" if ENVIRONMENT in TARGETS else "rds_egress_refreshed"


class DiagnosticFailure(Exception):
    """Carries only sanitized fields, never a provider message or response."""
    def __init__(self, stage, error):
        self.details = {"stage": stage, **error_details(error)}
        super().__init__(self.details["error_code"])


def error_details(error):
    if isinstance(error, urllib.error.HTTPError):
        status = error.code
        if type(status) is int and 400 <= status <= 599:
            code = {401: "API_UNAUTHORIZED", 403: "API_FORBIDDEN",
                    409: "API_CONFLICT", 429: "API_THROTTLED"}.get(
                        status, "API_SERVER_ERROR" if status >= 500 else "API_REJECTED")
            return {"error_code": code, "http_status": status,
                    "retryable": status in (408, 409, 429) or status >= 500}
    # urllib wraps DNS, TLS and socket failures in URLError.reason.
    if isinstance(error, urllib.error.URLError):
        error = error.reason
    if isinstance(error, socket.gaierror):
        temporary = error.errno == socket.EAI_AGAIN
        return {"error_code": "DNS_TEMPORARY" if temporary else "DNS_RESOLUTION_FAILED",
                "retryable": temporary}
    if isinstance(error, (TimeoutError, socket.timeout)):
        return {"error_code": "DEPENDENCY_TIMEOUT", "retryable": True}
    if isinstance(error, ssl.SSLError):
        return {"error_code": "TLS_FAILURE", "retryable": False}
    if isinstance(error, ConnectionError):
        return {"error_code": "CONNECTION_FAILED", "retryable": True}
    if isinstance(error, ValueError) and str(error) in (
            "RDS_DNS_INVALID", "RDS_POLICY_OWNERSHIP_INVALID", "STAGING_NAMESPACE_REQUIRED", "PRODUCTION_NAMESPACE_REQUIRED", "RDS_ENVIRONMENT_INVALID"):
        return {"error_code": str(error), "retryable": False}
    return {"error_code": "UNCLASSIFIED_FAILURE", "retryable": False}


def stage(name, operation):
    try:
        return operation()
    except DiagnosticFailure:
        raise
    except Exception as error:
        raise DiagnosticFailure(name, error) from None


def resolve():
    values = sorted({r[4][0] for r in socket.getaddrinfo(
        HOSTNAME, 3306, socket.AF_INET, socket.SOCK_STREAM)})
    if not 1 <= len(values) <= 4:
        raise ValueError("RDS_DNS_INVALID")
    # The fixed endpoint may resolve publicly during rollback or privately
    # through EKS peering. Only emit individual /32 rules, never whole subnets.
    subnets = [ipaddress.ip_network(cidr) for cidr in (
        "172.31.0.0/20", "172.31.16.0/20", "172.31.32.0/20")]
    for value in values:
        address = ipaddress.IPv4Address(value)
        if address.is_global and not address.is_multicast:
            continue
        # AWS reserves the first four and last address of each subnet.
        if any(net.network_address + 4 <= address < net.broadcast_address
               for net in subnets):
            continue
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
    if ENVIRONMENT not in TARGETS:
        raise ValueError("RDS_ENVIRONMENT_INVALID")
    base = Path("/var/run/secrets/kubernetes.io/serviceaccount")
    def check_namespace():
        if (base / "namespace").read_text().strip() != NAMESPACE:
            raise ValueError("PRODUCTION_NAMESPACE_REQUIRED" if ENVIRONMENT == "production" else "STAGING_NAMESPACE_REQUIRED")
    stage("namespace_check", check_namespace)
    context = stage("tls_setup", lambda: ssl.create_default_context(cafile=str(base / "ca.crt")))
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context))
    path = ("https://kubernetes.default.svc/apis/networking.k8s.io/v1/namespaces/"
            + NAMESPACE + "/networkpolicies/" + POLICY)

    def api_request(method, data=None):
        headers = {"Authorization": "Bearer " + (base / "token").read_text().strip()}
        if data is not None:
            headers["Content-Type"] = "application/json-patch+json"
        req = urllib.request.Request(path, method=method, headers=headers,
            data=json.dumps(data).encode() if data is not None else None)
        with opener.open(req, timeout=8) as response:
            return json.load(response)

    def request(method, data=None):
        return stage("api_get_policy" if method == "GET" else "api_patch_policy",
                     lambda: api_request(method, data))

    addresses = stage("dns_resolve", resolve)
    changed = stage("policy_reconcile", lambda: reconcile(request, addresses))
    print(json.dumps({RESULT_FIELD: True,
                      "address_count": len(addresses), "changed": changed}))


def entrypoint():
    try:
        main()
        return 0
    except Exception as error:
        # Never log projected tokens, HTTP headers or provider response bodies.
        details = error.details if isinstance(error, DiagnosticFailure) else {
            "stage": "initialization", **error_details(error)}
        print(json.dumps({RESULT_FIELD: False, **details}))
        return 1


if __name__ == "__main__":
    raise SystemExit(entrypoint())
