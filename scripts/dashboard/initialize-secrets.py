"""Initialize only the selected environment's dashboard secrets; never rotate existing keys.

No core database connection or application flag is changed. The outbox relay's
restricted core SQL identity is a separate migration/deployment gate.
"""

import json
import argparse
import logging
import secrets
import subprocess
import uuid

import boto3
from botocore.exceptions import ClientError

logging.disable(logging.CRITICAL)


def publish_version(store, key, payload, previous):
    """Promote only if AWSCURRENT still identifies the version we inspected."""
    token = str(uuid.uuid4())
    label = "dashboard-prepared-" + token
    created = store.put_secret_value(SecretId=key, ClientRequestToken=token,
        VersionStages=[label], SecretString=json.dumps(payload))
    params = dict(SecretId=key, VersionStage="AWSCURRENT", MoveToVersionId=created["VersionId"])
    if previous is not None:
        params["RemoveFromVersionId"] = previous
    # AWS rejects a mismatched previous version, or moving an existing stage
    # without naming its owner. A concurrent update is never overwritten.
    # AWS assigns AWSCURRENT to the very first version even with a custom
    # VersionStages label. Moving it to itself without RemoveFromVersionId
    # fails. Inspect only version metadata; never adopt another writer's value.
    if previous is None:
        stages = store.describe_secret(SecretId=key).get("VersionIdsToStages", {})
        current = [version for version, labels in stages.items() if "AWSCURRENT" in labels]
        if current != [created["VersionId"]]:
            raise RuntimeError("Concurrent first secret initialization; no promotion applied")
    else:
        store.update_secret_version_stage(**params)
    store.update_secret_version_stage(SecretId=key, VersionStage=label, RemoveFromVersionId=created["VersionId"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--environment", choices=["staging", "production"], default="staging")
    parser.add_argument("--only-budget", action="store_true", help="Write only the new budget secret; preserve all existing workload secret versions")
    args = parser.parse_args()
    environment = args.environment
    credentials = json.loads(
        subprocess.check_output(
            ["aws", "configure", "export-credentials", "--format", "process"]
        )
    )
    session = boto3.Session(
        aws_access_key_id=credentials["AccessKeyId"],
        aws_secret_access_key=credentials["SecretAccessKey"],
        aws_session_token=credentials.get("SessionToken"),
        region_name="eu-west-1",
    )
    if session.client("sts").get_caller_identity()["Account"] != "851725225123":
        raise RuntimeError("Unexpected AWS account")
    store = session.client("secretsmanager")
    values = {}
    versions = {}
    for name in [
        "clickhouse",
        "report-db",
        "analytics-state",
        "api",
        "collector",
        "processor",
        "worker",
        "relay",
        "privacy",
        "budget",
    ] + (["history"] if environment == "production" else []):
        key = f"{environment}/dashboard/{name}"
        try:
            current = store.get_secret_value(SecretId=key)
            values[name] = json.loads(current["SecretString"])
            versions[name] = current["VersionId"]
            if values[name].get("ANALYTICS_ENVIRONMENT", environment) != environment or (
                    environment == "production" and "dashboard-analytics-staging" in json.dumps(values[name])):
                raise RuntimeError("Dashboard secret environment mismatch")
        except ClientError as error:
            if error.response["Error"]["Code"] != "ResourceNotFoundException":
                raise RuntimeError("Cannot inspect dashboard secret") from None
            store.describe_secret(SecretId=key)
            values[name] = {}
            versions[name] = None

    def password(name, field):
        return values[name].setdefault(field, secrets.token_urlsafe(36))

    ch = values["clickhouse"]
    for field in [
        "ANALYTICS_PROCESSOR_PASSWORD",
        "ANALYTICS_READER_PASSWORD",
        "ANALYTICS_PUBLISHER_PASSWORD",
        "ANALYTICS_PRIVACY_PASSWORD",
    ]:
        password("clickhouse", field)
    password("report-db", "MARIADB_ROOT_PASSWORD")
    runtime = password("report-db", "DASHBOARD_DB_PASSWORD")
    privacy = password("report-db", "DASHBOARD_PRIVACY_DB_PASSWORD")
    retention = password("report-db", "DASHBOARD_RETENTION_DB_PASSWORD")
    values["report-db"]["MARIADB_DATABASE"] = "dashboard"
    for role in ["OPERATOR", "API", "COLLECTOR", "RELAY", "PROCESSOR", "PRIVACY"]:
        password("analytics-state", f"VALKEY_{role}_PASSWORD")
    namespace = f"dashboard-analytics-{environment}"
    sql = f"mysql://dashboard_runtime:{runtime}@report-db.{namespace}.svc.cluster.local:3306/dashboard"
    ch_url = f"https://clickhouse.{namespace}.svc.cluster.local:8443"
    common = {
        "ANALYTICS_ENVIRONMENT": environment,
        "ANALYTICS_TOS_REGION": "ap-southeast-1",
        "ANALYTICS_TOS_ENDPOINT": "tos-ap-southeast-1.bytepluses.com",
        "ANALYTICS_TOS_BUCKET": f"reab-dashboard-{environment}-events",
    }
    for role in ["collector", "relay", "processor", "privacy", "budget"]:
        values[role].update(common)
    for role in ["api", "collector", "relay", "processor", "privacy"]:
        pwd = values["analytics-state"][f"VALKEY_{role.upper()}_PASSWORD"]
        values[role][
            "ANALYTICS_REDIS_URL"
        ] = f"rediss://{role}:{pwd}@analytics-state.{namespace}.svc.cluster.local:6379"
    budget_password = password("budget", "VALKEY_BUDGET_PASSWORD")
    values["budget"]["ANALYTICS_REDIS_URL"] = f"rediss://budget:{budget_password}@analytics-state.{namespace}.svc.cluster.local:6379"
    values["privacy"][
        "ANALYTICS_BUDGET_REDIS_URL"
    ] = f"rediss://operator:{values['analytics-state']['VALKEY_OPERATOR_PASSWORD']}@analytics-state.{namespace}.svc.cluster.local:6379"
    for role in ["collector", "relay", "processor"]:
        for lane in ["client", "core"]:
            values[role][
                f"ANALYTICS_SQS_{lane.upper()}_URL"
            ] = f"https://sqs.eu-west-1.amazonaws.com/851725225123/dashboard-{environment}-{lane}"
    values["api"].update(
        {
            "DASHBOARD_STORE_DB_URL": sql,
            "ARTICLE_DRAFT_COVER_BUCKET": f"reab-dashboard-{environment}-covers",
            "ANALYTICS_ENVIRONMENT": environment,
        }
    )
    if environment == "production":
        password("relay", "ANALYTICS_OUTBOX_DB_PASSWORD")
        password("history", "DB_PASSWORD")
        values["history"].update({
            "ANALYTICS_ENVIRONMENT": environment,
            "DB_HOST": "production.c78qaw6caikt.eu-west-1.rds.amazonaws.com",
            "DB_PORT": "3306", "DB_DATABASE": "flightcontrol",
            "DB_USERNAME": "dashboard_production_history",
            "DASHBOARD_HISTORY_SOURCE_HOST": "production.c78qaw6caikt.eu-west-1.rds.amazonaws.com",
            "DASHBOARD_STORE_DB_URL": sql,
        })
    password("api", "DASHBOARD_CURSOR_SECRET")
    if not values["api"].get("ANALYTICS_SIGNING_PRIVATE_KEY"):
        code = "const c=require('crypto');const p=c.generateKeyPairSync('rsa',{modulusLength:2048});process.stdout.write(JSON.stringify({private:p.privateKey.export({type:'pkcs8',format:'pem'}),public:p.publicKey.export({type:'spki',format:'pem'})}));"
        pair = json.loads(subprocess.check_output(["node", "-e", code]))
        key_id = f"{environment}-dashboard-v1"
        values["api"].update(
            {
                "ANALYTICS_SIGNING_KEY_ID": key_id,
                "ANALYTICS_SIGNING_PRIVATE_KEY": pair["private"],
                "ANALYTICS_PUBLIC_KEYS_JSON": json.dumps(
                    {key_id: pair["public"]}
                ),
            }
        )
    values["collector"]["ANALYTICS_PUBLIC_KEYS_JSON"] = values["api"][
        "ANALYTICS_PUBLIC_KEYS_JSON"
    ]
    values["api"]["ANALYTICS_CLICKHOUSE_READER_PASSWORD"] = ch["ANALYTICS_READER_PASSWORD"]
    values["worker"].update(
        {
            "DASHBOARD_STORE_DB_URL": sql,
            "ANALYTICS_CLICKHOUSE_URL": ch_url,
            "ANALYTICS_CLICKHOUSE_READER": "report_reader",
            "ANALYTICS_CLICKHOUSE_READER_PASSWORD": ch["ANALYTICS_READER_PASSWORD"],
        }
    )
    for mode in ["READER", "WRITER"]:
        values["processor"].update(
            {
                f"ANALYTICS_CLICKHOUSE_{mode}": "processor",
                f"ANALYTICS_CLICKHOUSE_{mode}_PASSWORD": ch[
                    "ANALYTICS_PROCESSOR_PASSWORD"
                ],
            }
        )
        values["privacy"].update(
            {
                f"ANALYTICS_CLICKHOUSE_{mode}": "privacy_operator",
                f"ANALYTICS_CLICKHOUSE_{mode}_PASSWORD": ch[
                    "ANALYTICS_PRIVACY_PASSWORD"
                ],
            }
        )
    values["processor"]["ANALYTICS_CLICKHOUSE_URL"] = ch_url
    values["privacy"].update(
        {
            "ANALYTICS_CLICKHOUSE_URL": ch_url,
            "DASHBOARD_STORE_DB_URL": f"mysql://dashboard_privacy:{privacy}@report-db.{namespace}.svc.cluster.local:3306/dashboard",
            "DASHBOARD_RETENTION_DB_URL": f"mysql://dashboard_retention:{retention}@report-db.{namespace}.svc.cluster.local:3306/dashboard",
        }
    )
    for name, payload in values.items():
        if args.only_budget and name != "budget":
            continue
        if args.execute:
            publish_version(store, f"{environment}/dashboard/{name}", payload, versions[name])
        print(
            f"{environment}/dashboard/{name}: {'initialized' if args.execute else 'checked; no writes'}; private values withheld"
        )


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit(
            "Secret initialization failed; inspect privately. No private values printed."
        ) from None
