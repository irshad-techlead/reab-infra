"""Prepare only the encrypted Terraform metadata bucket; never stores event data."""

import argparse
import json
import subprocess

ACCOUNT = "851725225123"
BUCKET = f"reab-dashboard-infra-state-{ACCOUNT}"


def aws(*args, payload=None):
    command = ["aws", "--region", "eu-west-1", *args, "--output", "json"]
    if payload is not None:
        command += ["--cli-input-json", json.dumps(payload)]
    result = subprocess.run(command, capture_output=True, check=True)
    return json.loads(result.stdout) if result.stdout.strip() else {}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if aws("sts", "get-caller-identity")["Account"] != ACCOUNT:
        raise RuntimeError("Unexpected AWS account")
    names = {entry["Name"] for entry in aws("s3api", "list-buckets")["Buckets"]}
    print(f"Terraform metadata bucket: {BUCKET}; exists={BUCKET in names}")
    if not args.execute:
        return
    if BUCKET not in names:
        aws(
            "s3api",
            "create-bucket",
            payload={
                "Bucket": BUCKET,
                "CreateBucketConfiguration": {"LocationConstraint": "eu-west-1"},
                "ObjectOwnership": "BucketOwnerEnforced",
            },
        )
    aws(
        "s3api",
        "head-bucket",
        payload={"Bucket": BUCKET, "ExpectedBucketOwner": ACCOUNT},
    )
    aws(
        "s3api",
        "put-public-access-block",
        payload={
            "Bucket": BUCKET,
            "ExpectedBucketOwner": ACCOUNT,
            "PublicAccessBlockConfiguration": {
                key: True
                for key in [
                    "BlockPublicAcls",
                    "IgnorePublicAcls",
                    "BlockPublicPolicy",
                    "RestrictPublicBuckets",
                ]
            },
        },
    )
    aws(
        "s3api",
        "put-bucket-encryption",
        payload={
            "Bucket": BUCKET,
            "ExpectedBucketOwner": ACCOUNT,
            "ServerSideEncryptionConfiguration": {
                "Rules": [
                    {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}
                ]
            },
        },
    )
    aws(
        "s3api",
        "put-bucket-versioning",
        payload={
            "Bucket": BUCKET,
            "ExpectedBucketOwner": ACCOUNT,
            "VersioningConfiguration": {"Status": "Enabled"},
        },
    )
    policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "RequireTLS",
                "Effect": "Deny",
                "Principal": "*",
                "Action": "s3:*",
                "Resource": [f"arn:aws:s3:::{BUCKET}", f"arn:aws:s3:::{BUCKET}/*"],
                "Condition": {"Bool": {"aws:SecureTransport": "false"}},
            }
        ],
    }
    # This reserved bucket is owned by this bootstrap. Stop if another policy
    # exists, rather than silently overwriting unrelated access controls.
    try:
        existing = aws(
            "s3api",
            "get-bucket-policy",
            payload={"Bucket": BUCKET, "ExpectedBucketOwner": ACCOUNT},
        )
    except subprocess.CalledProcessError as error:
        if b"NoSuchBucketPolicy" not in error.stderr:
            raise RuntimeError("Cannot inspect metadata bucket policy") from None
    else:
        if json.loads(existing["Policy"]) != policy:
            raise RuntimeError("Existing metadata bucket policy requires review")
    aws(
        "s3api",
        "put-bucket-policy",
        payload={
            "Bucket": BUCKET,
            "ExpectedBucketOwner": ACCOUNT,
            "Policy": json.dumps(policy),
        },
    )
    aws(
        "s3api",
        "put-bucket-tagging",
        payload={
            "Bucket": BUCKET,
            "ExpectedBucketOwner": ACCOUNT,
            "Tagging": {
                "TagSet": [
                    {"Key": "Project", "Value": "dashboard-pilot"},
                    {"Key": "Purpose", "Value": "terraform-metadata"},
                ]
            },
        },
    )
    print(
        "Encrypted, private, versioned state bucket ready. Use separate environment keys and S3 lock files."
    )


if __name__ == "__main__":
    main()
