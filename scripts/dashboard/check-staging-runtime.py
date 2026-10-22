"""Read-only validation of staging API wiring and disabled analytics flags."""

from pathlib import Path
import subprocess
import yaml

root = Path(__file__).resolve().parents[2]


def render(environment):
    return list(
        yaml.safe_load_all(
            subprocess.check_output(
                [
                    "kubectl",
                    "kustomize",
                    str(root / "manifests/apps" / environment / "backend"),
                ],
                text=True,
            )
        )
    )


stage = render("staging")
backend = next(
    r for r in stage if r["kind"] == "Deployment" and r["metadata"]["name"] == "backend"
)
pod = backend["spec"]["template"]["spec"]
app = next(c for c in pod["containers"] if c["name"] == "backend")
values = {e["name"]: e.get("value") for e in app["env"]}
for name in [
    "CREATOR_DASHBOARD_REPORTS_ENABLED",
    "ANALYTICS_COLLECTION_ENABLED",
    "DASHBOARD_SERVER_EVENTS_ENABLED",
    "DASHBOARD_REPORT_WORKER_ENABLED",
    "ARTICLE_DRAFTS_ENABLED",
    "DASHBOARD_MEASUREMENT_PROJECTIONS_ENABLED",
]:
    assert values[name] == "false", name + " must remain disabled"
assert values["DASHBOARD_PROCESS_ROLE"] == "api"
assert values["DASHBOARD_REPORT_PROVIDER"] == "clickhouse"
assert (
    values["ANALYTICS_CA_FILE"]
    == values["NODE_EXTRA_CA_CERTS"]
    == "/etc/analytics-tls/ca.crt"
)
assert [r["secretRef"]["name"] for r in app["envFrom"]] == [
    "backend-secrets",
    "dashboard-runtime",
]
for init in pod["initContainers"]:
    assert "dashboard-runtime" not in str(
        init
    ), "Core migrations must not receive analytics credentials"
runtime = next(
    r
    for r in stage
    if r["kind"] == "ExternalSecret" and r["metadata"]["name"] == "dashboard-runtime"
)
assert runtime["spec"]["dataFrom"] == [{"extract": {"key": "staging/dashboard/api"}}]
ca_volume = next(v for v in pod["volumes"] if v["name"] == "dashboard-ca")
ca = next(
    r
    for r in stage
    if r["kind"] == "ConfigMap"
    and r["metadata"]["name"] == ca_volume["configMap"]["name"]
)
pem = ca["data"]["ca.crt"]
assert pem.startswith("-----BEGIN CERTIFICATE-----") and "PRIVATE KEY" not in pem
subprocess.run(
    ["openssl", "x509", "-noout", "-checkend", "2592000"],
    input=pem,
    text=True,
    capture_output=True,
    check=True,
)
production = render("production")
assert all(
    "dashboard-runtime" not in str(r) and "dashboard-analytics-ca" not in str(r)
    for r in production
), "Dashboard API wiring must be staging-only"
print(
    "Staging API has scoped credentials and public CA; all dashboard activation flags are off; production wiring is unchanged"
)
