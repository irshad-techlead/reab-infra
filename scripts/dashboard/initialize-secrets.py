"""Initialize only the new staging dashboard secrets; never rotate existing keys.

No core database connection or application flag is changed. The outbox relay's
restricted core SQL identity is a separate migration/deployment gate.
"""

import json
import argparse
import logging
import secrets
import subprocess

import boto3
from botocore.exceptions import ClientError

logging.disable(logging.CRITICAL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--only-budget", action="store_true", help="Write only the new budget secret; preserve all existing workload secret versions")
    args = parser.parse_args()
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
    ]:
        key = f"staging/dashboard/{name}"
        try:
            values[name] = json.loads(
                store.get_secret_value(SecretId=key)["SecretString"]
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ResourceNotFoundException":
                raise RuntimeError("Cannot inspect staging secret") from None
            store.describe_secret(SecretId=key)
            values[name] = {}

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
    namespace = "dashboard-analytics-staging"
    sql = f"mysql://dashboard_runtime:{runtime}@report-db.{namespace}.svc.cluster.local:3306/dashboard"
    ch_url = f"https://clickhouse.{namespace}.svc.cluster.local:8443"
    common = {
        "ANALYTICS_ENVIRONMENT": "staging",
        "ANALYTICS_TOS_REGION": "ap-southeast-1",
        "ANALYTICS_TOS_ENDPOINT": "tos-ap-southeast-1.bytepluses.com",
        "ANALYTICS_TOS_BUCKET": "reab-dashboard-staging-events",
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
            ] = f"https://sqs.eu-west-1.amazonaws.com/851725225123/dashboard-staging-{lane}"
    values["api"].update(
        {
            "DASHBOARD_STORE_DB_URL": sql,
            "ARTICLE_DRAFT_COVER_BUCKET": "reab-dashboard-staging-covers",
            "ANALYTICS_ENVIRONMENT": "staging",
        }
    )
    password("api", "DASHBOARD_CURSOR_SECRET")
    if not values["api"].get("ANALYTICS_SIGNING_PRIVATE_KEY"):
        code = "const c=require('crypto');const p=c.generateKeyPairSync('rsa',{modulusLength:2048});process.stdout.write(JSON.stringify({private:p.privateKey.export({type:'pkcs8',format:'pem'}),public:p.publicKey.export({type:'spki',format:'pem'})}));"
        pair = json.loads(subprocess.check_output(["node", "-e", code]))
        values["api"].update(
            {
                "ANALYTICS_SIGNING_KEY_ID": "staging-20261021",
                "ANALYTICS_SIGNING_PRIVATE_KEY": pair["private"],
                "ANALYTICS_PUBLIC_KEYS_JSON": json.dumps(
                    {"staging-20261021": pair["public"]}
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
            store.put_secret_value(
                SecretId=f"staging/dashboard/{name}", SecretString=json.dumps(payload)
            )
        print(
            f"staging/dashboard/{name}: {'initialized' if args.execute else 'checked; no writes'}; private values withheld"
        )


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit(
            "Secret initialization failed; inspect privately. No private values printed."
        ) from None
