"""Read-only validation of staging API wiring and all-account analytics admission."""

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
producers_paused = values.get("DASHBOARD_STAGING_ANALYTICS_PAUSED") == "true"
paused_flags = {"CREATOR_DASHBOARD_REPORTS_ENABLED", "ANALYTICS_COLLECTION_ENABLED",
                "DASHBOARD_SERVER_EVENTS_ENABLED", "DASHBOARD_AUTOMATIC_REFRESH_ENABLED"}
assert values["DASHBOARD_RETAINED_STORE_BYTES"] == "4294967296"
assert values["BYTE_PROGRESS_PIPELINE_ENABLED"] == "true"
for name in ["CREATOR_DASHBOARD_REPORTS_ENABLED", "ANALYTICS_COLLECTION_ENABLED",
             "DASHBOARD_SERVER_EVENTS_ENABLED", "DASHBOARD_MEASUREMENT_PROJECTIONS_ENABLED",
             "DASHBOARD_COLLECTION_HISTORY_ENABLED", "DASHBOARD_AUTOMATIC_REFRESH_ENABLED",
             "DASHBOARD_DIRECT_READS_ENABLED", "DASHBOARD_BACKGROUND_SECTIONS_ENABLED", "DASHBOARD_RETAINED_FACTS_ENABLED", "DASHBOARD_RETAINED_HISTORY_ENABLED"]:
    expected = "false" if producers_paused and name in paused_flags else "true"
    assert values[name] == expected, name + " must match the explicit staging producer state"
for name in ["DASHBOARD_REPORT_WORKER_ENABLED", "ARTICLE_DRAFTS_ENABLED"]:
    assert values[name] == "false", name + " stays disabled on core"
cohort = list(yaml.safe_load_all(subprocess.check_output(
    ["kubectl", "kustomize", str(root / "manifests/analytics-pilot/staging-cohort")], text=True)))
history_disk = next(d for d in cohort if d["kind"] == "PersistentVolumeClaim" and d["metadata"]["name"] == "data-report-db-0")
assert history_disk["spec"]["resources"]["requests"]["storage"] == "8Gi"
runtime_values = next(d["data"] for d in cohort if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "analytics-runtime")
assert values["BYTE_PROGRESS_PIPELINE_ENABLED"] == runtime_values["BYTE_PROGRESS_PIPELINE_ENABLED"]
for name in ["DASHBOARD_GUEST_COLLECTION_ENABLED", "DASHBOARD_LEARNING_INTERACTIONS_ENABLED"]:
    expected = "false" if producers_paused and name == "DASHBOARD_GUEST_COLLECTION_ENABLED" else "true"
    assert values[name] == expected and runtime_values[name] == "true", name + " must preserve the drain-before-pause boundary"
event_roles = [d for d in cohort if d["kind"] == "Deployment" and d["metadata"]["name"] in ["collector", "processor", "relay", "worker"]]
assert len(event_roles) == 4
assert len({d["spec"]["template"]["spec"]["containers"][0]["image"] for d in event_roles}) == 1
for deployment in event_roles:
    assert deployment["spec"]["template"]["metadata"]["annotations"]["analytics.reab.com/event-coverage"] == "learning-guest-explore-v1"
processor = next(d for d in cohort if d["kind"] == "Deployment" and d["metadata"]["name"] == "processor")
processor_env = {e["name"]: e for e in processor["spec"]["template"]["spec"]["containers"][0]["env"]}
assert processor_env["DASHBOARD_STORE_DB_URL"]["valueFrom"]["secretKeyRef"] == {
    "name": "processor-credentials", "key": "DASHBOARD_PROGRESS_DB_URL"}
relay = next(d for d in cohort if d["kind"] == "Deployment" and d["metadata"]["name"] == "relay")
relay_env = {e["name"]: e for e in relay["spec"]["template"]["spec"]["containers"][0]["env"]}
assert relay_env["DASHBOARD_STORE_DB_URL"]["valueFrom"]["secretKeyRef"] == {
    "name": "relay-credentials", "key": "DASHBOARD_PROGRESS_RELAY_DB_URL"}
operator_secret = next(d for d in stage if d["kind"] == "ExternalSecret" and d["metadata"]["name"] == "progress-cutover-credentials")
assert "dataFrom" not in operator_secret["spec"]
assert operator_secret["spec"]["data"] == [{"secretKey": "DASHBOARD_PROGRESS_OPERATOR_DB_URL",
    "remoteRef": {"key": "staging/dashboard/report-db", "property": "DASHBOARD_PROGRESS_OPERATOR_DB_URL"}}]
assert values["DASHBOARD_STAGING_ALL_ACCOUNTS_ENABLED"] == runtime_values["DASHBOARD_STAGING_ALL_ACCOUNTS_ENABLED"] == "true"
assert values["ANALYTICS_ENVIRONMENT"] == runtime_values["ANALYTICS_ENVIRONMENT"] == "staging"
for name in ["ANALYTICS_COLLECTION_ALLOWED_ACTORS", "DASHBOARD_REFRESH_ALLOWED_OWNERS"]:
    assert values[name] == runtime_values[name] == "83267,104392"
for name in ["ANALYTICS_CLIENT_BATCHES_DAY", "ANALYTICS_CORE_BATCHES_DAY", "ANALYTICS_BATCHES_MONTH", "ANALYTICS_VARIABLE_BUDGET_NANOUSD"]:
    assert values[name] == runtime_values[name]
assert values["ANALYTICS_VARIABLE_BUDGET_NANOUSD"] == "1000000000"
assert all("replicas" not in d["spec"] for d in cohort if d["kind"] in ["Deployment", "StatefulSet"]), "Active-cohort runtime counts belong to bounded backup/recovery; Git must not restart stopped stores"
for d in cohort:
    if d["kind"] == "CronJob":
        if d["metadata"]["name"] in ["dashboard-report-refresh", "dashboard-archive-retention"]:
            assert "suspend" not in d["spec"], "Git must not resume maintenance during backup"
        else:
            assert d["spec"]["suspend"] is False
journal = next(d for d in cohort if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "analytics-backup-state")
assert journal["metadata"]["annotations"]["kustomize.toolkit.fluxcd.io/ssa"] == "IfNotPresent"
assert "data" not in journal, "Only backup/recovery may manage the durable journal"
policy = next(d for d in cohort if d["kind"] == "NetworkPolicy" and d["metadata"]["name"] == "relay-staging-rds")
assert policy["metadata"]["annotations"]["kustomize.toolkit.fluxcd.io/ssa"] == "IfNotPresent"
assert policy["spec"]["egress"] == []  # created closed; only the DNS reconciler fills this
flux = yaml.safe_load((root / "manifests/clusters/main/dashboard-staging.yaml").read_text())
assert flux["spec"]["path"] in ["./manifests/analytics-pilot/staging-cohort", "./manifests/analytics-pilot/staging-paused"]
if flux["spec"]["path"].endswith("staging-paused"):
    assert producers_paused, "Stop API producers before pausing stores"
    paused = list(yaml.safe_load_all(subprocess.check_output(["kubectl", "kustomize", str(root / "manifests/analytics-pilot/staging-paused")], text=True)))
    assert all(d["spec"].get("replicas") == 0 for d in paused if d["kind"] in ["Deployment", "StatefulSet"])
    assert all(d["spec"].get("suspend") is True for d in paused if d["kind"] == "CronJob")
    assert not any(d["kind"] == "HTTPRoute" for d in paused)
assert flux["spec"]["prune"] is False
# Match the installed/repository Flux CRD instead of assuming newer fields exist.
crds = yaml.safe_load_all((root / "manifests/clusters/main/flux-system/gotk-components.yaml").read_text())
crd = next(d for d in crds if d and d.get("kind") == "CustomResourceDefinition" and d["metadata"]["name"] == "kustomizations.kustomize.toolkit.fluxcd.io")
version = next(v for v in crd["spec"]["versions"] if v["name"] == flux["apiVersion"].split("/")[-1])
fields = version["schema"]["openAPIV3Schema"]["properties"]["spec"]["properties"]
assert set(flux["spec"]) <= set(fields), "Cohort Flux fields must match the installed CRD"
assert values["DASHBOARD_PROCESS_ROLE"] == "api"
assert values["DASHBOARD_REPORT_PROVIDER"] == "clickhouse"
assert values["ANALYTICS_CLICKHOUSE_READER"] == "report_reader"
assert values["ANALYTICS_CLICKHOUSE_URL"] == "https://clickhouse.dashboard-analytics-staging.svc.cluster.local:8443"
reads_policy = next(d for d in cohort if d["kind"] == "NetworkPolicy" and d["metadata"]["name"] == "dashboard-reads-from-staging-api")
assert reads_policy["metadata"].get("namespace") == "dashboard-analytics-staging", "The outer cohort policy needs an explicit namespace; the nested staging transformer does not apply to it"
assert reads_policy["spec"]["podSelector"]["matchLabels"] == {"app": "clickhouse"}
assert reads_policy["spec"]["ingress"][0]["ports"] == [{"protocol": "TCP", "port": 8443}]
assert reads_policy["spec"]["ingress"][0]["from"] == [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "staging"}}, "podSelector": {"matchLabels": {"app": "backend"}}}]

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
assert all("staging/dashboard/" not in str(r) and "dashboard-analytics-staging" not in str(r)
    for r in production), "Production must never use staging analytics credentials or services"
prod_api = next(d for d in production if d["kind"] == "Deployment" and d["metadata"]["name"] == "backend")
prod_container = next(c for c in prod_api["spec"]["template"]["spec"]["containers"] if c["name"] == "backend")
assert all(e.get("secretRef", {}).get("name") != "dashboard-runtime" for e in prod_container.get("envFrom", [])), "Select analytics secret keys explicitly on production"
prod_values = {e["name"]: e.get("value") for e in prod_container["env"]}
assert prod_values["ANALYTICS_ENVIRONMENT"] == "production"
assert prod_values["DASHBOARD_STAGING_ALL_ACCOUNTS_ENABLED"] == "false"
assert prod_values["BYTE_PROGRESS_PIPELINE_ENABLED"] == "true"
production_selection = yaml.safe_load((root / "manifests/clusters/main/dashboard-production.yaml").read_text())
assert production_selection["spec"]["path"] == "./manifests/analytics-pilot/production-progress", "Production progress authority requires its scoped processor/relay overlay"
print(
    "Staging API has scoped credentials and public CA; all-staging admission and bootstrap IDs are consistent across API/analytics; production uses isolated explicit credentials"
)
