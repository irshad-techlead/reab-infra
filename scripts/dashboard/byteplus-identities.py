"""Scope dashboard identities inside the existing BytePlus account.

Operator only. Requires the pinned operator requirements and AWS CLI. Provisioning
keys are supplied in the process environment; created keys go directly to AWS
Secrets Manager through the SDK in memory. Neither API responses nor credentials are logged.
"""

import argparse
import json
import logging
import os
import subprocess

import requests
import boto3
from byteplussdkcore.signv4 import SignerV4

logging.disable(logging.CRITICAL)
PREFIX = "dashboard-staging"
EVENTS = "reab-dashboard-staging-events"
COVERS = "reab-dashboard-staging-covers"


class IamFailure(Exception):
    pass


def iam(action, **params):
    query = {"Action": action, "Version": "2018-01-01", **params}
    headers = {"Host": "open.byteplusapi.com", "Accept": "application/json"}
    SignerV4.sign(
        "/",
        "GET",
        headers,
        "",
        {},
        query,
        os.environ["ANALYTICS_PROVISION_ACCESS_KEY"],
        os.environ["ANALYTICS_PROVISION_SECRET_KEY"],
        "ap-singapore-1",
        "iam",
    )
    try:
        response = requests.get(
            "https://open.byteplusapi.com/",
            params=query,
            headers=headers,
            timeout=15,
            allow_redirects=False,
        )
        body = response.json()
    except Exception:
        raise IamFailure(f"{action}: transport failure; inspect privately") from None
    error = body.get("ResponseMetadata", {}).get("Error")
    if error or response.status_code != 200:
        raise IamFailure(f"{action}: {(error or {}).get('Code', response.status_code)}")
    return body.get("Result", {})


def allow(actions, resources, condition=None):
    row = {"Effect": "Allow", "Action": actions, "Resource": resources}
    if condition:
        row["Condition"] = condition
    return row


def policies(privacy_erasure=True):
    bucket = f"trn:tos:::{EVENTS}"
    inspect = allow(["tos:GetBucketACL", "tos:GetBucketPolicy"], [bucket])
    rows = {}
    for role, lane in [("collector", "client"), ("relay", "core")]:
        rows[role] = {
            "Statement": [
                inspect,
                allow(["tos:PutObject"], [f"{bucket}/events/{lane}/*"]),
            ]
        }
    rows["processor"] = {
        "Statement": [
            allow(
                ["tos:ListBucket"],
                [bucket],
                {
                    "StringLike": {
                        "tos:prefix": [
                            "events/client/*",
                            "events/core/*",
                            "control/tombstones/*",
                        ]
                    }
                },
            ),
            allow(
                ["tos:GetObject"],
                [f"{bucket}/events/*", f"{bucket}/control/tombstones/*"]
                + ([f"{bucket}/control/redactions/*"] if privacy_erasure else []),
            ),
        ]
    }
    covers = f"trn:tos:::{COVERS}"
    # No events, media, erasure, payment, IAM or mutation access. The separate
    # billing key is this same narrowly scoped identity, not an application key.
    rows["budget"] = {
        "Statement": [
            inspect,
            allow(["tos:GetObject", "tos:PutObject"], [f"{bucket}/control/budgets/*"]),
            allow(["billing:ListBillOverviewByProd"], ["*"]),
        ]
    }
    rows["covers"] = {
        "Statement": [
            allow(["tos:GetBucketACL", "tos:GetBucketPolicy"], [covers]),
            allow(
                ["tos:GetObject", "tos:PutObject", "tos:DeleteObject"],
                [f"{covers}/draft-covers/*"],
            ),
        ]
    }
    rows["privacy"] = {
        "Statement": [
            (
                allow(
                    [
                        "tos:GetBucketACL",
                        "tos:GetBucketPolicy",
                        "tos:GetBucketVersioning",
                        "tos:GetLifecycleConfiguration",
                    ],
                    [bucket],
                )
                if privacy_erasure
                else inspect
            ),
            allow(
                ["tos:ListBucket"],
                [bucket],
                {
                    "StringLike": {
                        "tos:prefix": ["control/tombstones/*"]
                        + (
                            ["events/client/*", "events/core/*"]
                            if privacy_erasure
                            else []
                        )
                    }
                },
            ),
            allow(
                ["tos:GetObject", "tos:PutObject"],
                [f"{bucket}/control/tombstones/*"]
                + (
                    [f"{bucket}/control/redactions/*", f"{bucket}/control/budgets/*"]
                    if privacy_erasure
                    else []
                ),
            ),
        ]
    }
    if privacy_erasure:
        rows["privacy"]["Statement"].append(
            allow(
                ["tos:GetObject", "tos:PutObject", "tos:DeleteObject"],
                [f"{bucket}/events/*"],
            )
        )
        rows["retention"] = {
            "Statement": [
                allow(
                    [
                        "tos:GetBucketACL",
                        "tos:GetBucketPolicy",
                        "tos:GetBucketVersioning",
                        "tos:GetLifecycleConfiguration",
                    ],
                    [bucket],
                ),
                allow(
                    ["tos:ListBucket"],
                    [bucket],
                    {
                        "StringLike": {
                            "tos:prefix": ["events/client/*", "events/core/*"]
                        }
                    },
                ),
                allow(["tos:GetObject", "tos:DeleteObject"], [f"{bucket}/events/*"]),
            ]
        }
    return rows


def aws(*args, payload=None):
    if payload is not None:
        if args != ("secretsmanager", "put-secret-value"):
            raise RuntimeError("Unsupported secret operation")
        credentials = json.loads(
            subprocess.check_output(
                ["aws", "configure", "export-credentials", "--format", "process"]
            )
        )
        client = boto3.client(
            "secretsmanager",
            region_name="eu-west-1",
            aws_access_key_id=credentials["AccessKeyId"],
            aws_secret_access_key=credentials["SecretAccessKey"],
            aws_session_token=credentials.get("SessionToken"),
        )
        try:
            return client.put_secret_value(**payload)
        except Exception:
            raise RuntimeError(
                "Secret persistence failed; inspect permissions privately"
            ) from None
    command = ["aws", "--region", "eu-west-1", *args, "--output", "json"]
    result = subprocess.run(command, capture_output=True)
    if result.returncode:
        # Do not include a raw AWS/HTTP exception or stdin in any log.
        raise RuntimeError("AWS operation failed; inspect permissions privately")
    return json.loads(result.stdout) if result.stdout.strip() else {}


def current_secret(secret):
    p = subprocess.run(
        [
            "aws",
            "--region",
            "eu-west-1",
            "secretsmanager",
            "get-secret-value",
            "--secret-id",
            secret,
            "--output",
            "json",
        ],
        capture_output=True,
    )
    if p.returncode:
        if b"ResourceNotFoundException" in p.stderr:
            # Metadata must already exist; a missing version is acceptable.
            aws("secretsmanager", "describe-secret", "--secret-id", secret)
            return {}
        raise RuntimeError("Cannot inspect dashboard secret privately")
    return json.loads(json.loads(p.stdout)["SecretString"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment", choices=["staging", "production"], default="staging")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--only-role", choices=list(policies()), help="Limit provisioning to this exact dashboard identity")
    parser.add_argument(
        "--reconcile-unpublished-key",
        action="store_true",
        help="Disable/delete keys on these exact new users only when the corresponding secret has no published key",
    )
    parser.add_argument(
        "--upgrade-cover-cleanup",
        action="store_true",
        help="Upgrade only the exact prior covers policy with scoped DeleteObject; preserve all keys",
    )
    parser.add_argument(
        "--upgrade-privacy-erasure",
        action="store_true",
        help="Upgrade only the exact prior privacy/processor policies for bounded archive erasure; preserve existing keys",
    )
    args = parser.parse_args()
    global PREFIX, EVENTS, COVERS
    PREFIX = f"dashboard-{args.environment}"
    EVENTS = f"reab-dashboard-{args.environment}-events"
    COVERS = f"reab-dashboard-{args.environment}-covers"
    if args.upgrade_cover_cleanup and not args.apply:
        raise RuntimeError("Cover policy upgrade requires explicit apply")
    if args.upgrade_privacy_erasure and not args.apply:
        raise RuntimeError("Privacy policy upgrade requires explicit apply")
    if aws("sts", "get-caller-identity")["Account"] != "851725225123":
        raise RuntimeError("Unexpected AWS account")
    for role, document in policies().items():
        if args.only_role and args.only_role != role:
            continue
        user = f"{PREFIX}-{role}"
        secret = f"{args.environment}/dashboard/{role if role in ['collector','relay','processor','budget'] else 'api' if role == 'covers' else 'privacy'}"
        if not args.apply:
            print(json.dumps({"user": user, "policy": document, "secret": secret}))
            continue
        # Existing users must have only this exact policy. Never silently alter
        # an existing broad identity, or grant dashboard access to a media user.
        attached = None
        try:
            iam("GetUser", UserName=user)
            attached = iam("ListAttachedUserPolicies", UserName=user).get(
                "AttachedPolicyMetadata", []
            )
        except IamFailure as error:
            if not any(
                code in str(error)
                for code in [
                    "NoSuchEntity",
                    "UserNotExist",
                    "EntityNotExist",
                    "UserNotFound",
                ]
            ):
                raise
            iam(
                "CreateUser",
                UserName=user,
                Description=f"Private {args.environment} dashboard workload; existing BytePlus account",
            )
        policy_name = f"{user}-tos"
        if attached:
            if len(attached) != 1 or attached[0]["PolicyName"] != policy_name:
                raise RuntimeError(f"Existing {user} permissions require review")
            policy = iam(
                "GetPolicy",
                PolicyName=policy_name,
                PolicyType=attached[0]["PolicyType"],
            )["Policy"]
        else:
            policy = iam(
                "CreatePolicy",
                PolicyName=policy_name,
                PolicyDocument=json.dumps(document),
            )["Policy"]
        existing_document = policy.get("PolicyDocument")
        if existing_document and json.loads(existing_document) != document:
            previous = json.loads(json.dumps(document))
            if role == "covers":
                previous["Statement"][1]["Action"].remove("tos:DeleteObject")
            cover_upgrade = (
                args.upgrade_cover_cleanup
                and role == "covers"
                and json.loads(existing_document) == previous
            )
            privacy_upgrade = (
                args.upgrade_privacy_erasure
                and role in ["privacy", "processor"]
                and json.loads(existing_document)
                == policies(privacy_erasure=False)[role]
            )
            if not (cover_upgrade or privacy_upgrade):
                raise RuntimeError(f"Existing {user} policy differs; no overwrite")
            iam(
                "UpdatePolicy",
                PolicyName=policy_name,
                NewPolicyDocument=json.dumps(document),
            )
            verified = iam(
                "GetPolicy", PolicyName=policy_name, PolicyType=policy["PolicyType"]
            )["Policy"]
            if json.loads(verified["PolicyDocument"]) != document:
                raise RuntimeError("Scoped policy upgrade verification failed")
        if not attached:
            iam(
                "AttachUserPolicy",
                UserName=user,
                PolicyName=policy_name,
                PolicyType=policy["PolicyType"],
            )
        values = current_secret(secret)
        # Both clients use the same narrow budget identity. Existing published
        # keys are preserved on reruns just like the other dashboard identities.
        ak_name = (
            "ARTICLE_DRAFT_COVER_ACCESS_KEY"
            if role == "covers"
            else (
                "ANALYTICS_RETENTION_TOS_ACCESS_KEY"
                if role == "retention"
                else "ANALYTICS_TOS_ACCESS_KEY"
            )
        )
        sk_name = (
            "ARTICLE_DRAFT_COVER_SECRET_KEY"
            if role == "covers"
            else (
                "ANALYTICS_RETENTION_TOS_SECRET_KEY"
                if role == "retention"
                else "ANALYTICS_TOS_SECRET_KEY"
            )
        )
        if values.get(ak_name) and values.get(sk_name):
            if role == "budget" and not (values.get("ANALYTICS_BILLING_ACCESS_KEY") and values.get("ANALYTICS_BILLING_SECRET_KEY")):
                values.update({"ANALYTICS_BILLING_ACCESS_KEY": values[ak_name], "ANALYTICS_BILLING_SECRET_KEY": values[sk_name]})
                aws("secretsmanager", "put-secret-value", payload={"SecretId": secret, "SecretString": json.dumps(values)})
            print(f"{user}: scoped policy checked; existing secret retained")
            continue
        unstored = iam("ListAccessKeys", UserName=user).get("AccessKeyMetadata", [])
        if unstored and not args.reconcile_unpublished_key:
            raise RuntimeError(
                f"{user} has an unstored key; reconcile privately before retrying"
            )
        for previous in unstored:
            if previous.get("UserName") != user:
                raise RuntimeError("Key ownership mismatch; no key changes applied")
            iam(
                "UpdateAccessKey",
                AccessKeyId=previous["AccessKeyId"],
                Status="inactive",
            )
            iam("DeleteAccessKey", AccessKeyId=previous["AccessKeyId"])
        key = iam("CreateAccessKey", UserName=user)["AccessKey"]
        if key.get("UserName") != user:
            raise RuntimeError(
                "Created key ownership mismatch; inspect privately before proceeding"
            )
        values.update({ak_name: key["AccessKeyId"], sk_name: key["SecretAccessKey"]})
        if role == "budget":
            values.update({"ANALYTICS_BILLING_ACCESS_KEY": key["AccessKeyId"], "ANALYTICS_BILLING_SECRET_KEY": key["SecretAccessKey"]})
        try:
            aws(
                "secretsmanager",
                "put-secret-value",
                payload={"SecretId": secret, "SecretString": json.dumps(values)},
            )
        except Exception:
            iam("UpdateAccessKey", AccessKeyId=key["AccessKeyId"], Status="inactive")
            iam("DeleteAccessKey", AccessKeyId=key["AccessKeyId"])
            raise
        print(f"{user}: scoped policy and Secrets Manager key stored")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(
            str(error)
            if isinstance(error, (RuntimeError, IamFailure))
            else "Provisioning failed; inspect privately"
        )
        raise SystemExit(1)
