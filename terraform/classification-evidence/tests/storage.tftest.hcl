mock_provider "aws" {
  override_during = plan
  mock_data "aws_eks_cluster" {
    defaults = { identity = [{ oidc = [{ issuer = "https://oidc.eks.eu-west-1.amazonaws.com/id/EXAMPLE" }] }] }
  }
  mock_resource "aws_s3_bucket" {
    defaults = { id = "reab-staging-analysis-851725225123-eu-west-1", arn = "arn:aws:s3:::reab-staging-analysis-851725225123-eu-west-1" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::851725225123:role/reab-staging-classification-evidence" }
  }
  mock_resource "aws_kms_key" {
    defaults = { arn = "arn:aws:kms:eu-west-1:851725225123:key/11111111-1111-1111-1111-111111111111" }
  }
}

run "disabled_creates_nothing" {
  command = plan
  assert {
    condition     = length(aws_s3_bucket.evidence) == 0 && length(aws_kms_key.evidence) == 0 && length(aws_iam_role.evidence) == 0 && length(data.aws_eks_cluster.existing) == 0
    error_message = "Default configuration must not create or discover cloud resources."
  }
}

run "staging_storage_is_private_and_bounded" {
  command = plan
  variables { enabled = true }
  assert {
    condition     = aws_s3_bucket.evidence[0].force_destroy == false && aws_s3_bucket.evidence[0].bucket == "reab-staging-analysis-851725225123-eu-west-1"
    error_message = "Evidence must stay in its dedicated staging bucket without force deletion."
  }
  assert {
    condition     = aws_s3_bucket_public_access_block.evidence[0].block_public_acls && aws_s3_bucket_public_access_block.evidence[0].block_public_policy && aws_s3_bucket_public_access_block.evidence[0].ignore_public_acls && aws_s3_bucket_public_access_block.evidence[0].restrict_public_buckets
    error_message = "All public access block settings must be enabled."
  }
  assert {
    condition     = aws_s3_bucket_ownership_controls.evidence[0].rule[0].object_ownership == "BucketOwnerEnforced" && aws_kms_key.evidence[0].enable_key_rotation && aws_kms_key.evidence[0].deletion_window_in_days == 30
    error_message = "Disable ACLs and retain protected rotating KMS keys."
  }
  assert {
    condition     = one(aws_s3_bucket_server_side_encryption_configuration.evidence[0].rule).apply_server_side_encryption_by_default[0].sse_algorithm == "aws:kms" && one(aws_s3_bucket_server_side_encryption_configuration.evidence[0].rule).bucket_key_enabled == false
    error_message = "Use KMS encryption with object-scoped encryption context."
  }
  assert {
    condition     = one(aws_s3_bucket_lifecycle_configuration.evidence[0].rule).filter[0].prefix == "analysis/v1/" && one(aws_s3_bucket_lifecycle_configuration.evidence[0].rule).expiration[0].days == 1 && one(aws_s3_bucket_lifecycle_configuration.evidence[0].rule).abort_incomplete_multipart_upload[0].days_after_initiation == 1
    error_message = "All analysis objects, including orphans, must expire without relying on upload tags."
  }
  assert {
    condition     = jsondecode(aws_iam_role.evidence[0].assume_role_policy).Statement[0].Condition.StringEquals["oidc.eks.eu-west-1.amazonaws.com/id/EXAMPLE:sub"] == "system:serviceaccount:staging:classification-evidence" && jsondecode(aws_iam_role.evidence[0].assume_role_policy).Statement[0].Condition.StringEquals["oidc.eks.eu-west-1.amazonaws.com/id/EXAMPLE:aud"] == "sts.amazonaws.com"
    error_message = "Only the exact staging evidence service account may assume this role."
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.evidence[0].policy).Statement[0].Action == ["s3:GetObject", "s3:PutObject", "s3:PutObjectTagging"] && endswith(jsondecode(aws_iam_role_policy.evidence[0].policy).Statement[0].Resource, "/analysis/v1/*") && jsondecode(aws_iam_role_policy.evidence[0].policy).Statement[1].Condition.StringEquals["kms:ViaService"] == "s3.eu-west-1.amazonaws.com"
    error_message = "Runtime may only read/write evidence through S3, without listing, deleting or access to other buckets."
  }
}

run "bucket_rejects_legacy_credentials_and_wrong_encryption" {
  command = plan
  variables { enabled = true }
  assert {
    condition     = jsondecode(aws_kms_key.evidence[0].policy).Statement[1].Effect == "Deny" && jsondecode(aws_kms_key.evidence[0].policy).Statement[1].Condition.ArnNotEquals["aws:PrincipalArn"] == "arn:aws:iam::851725225123:role/reab-staging-classification-evidence" && jsondecode(aws_kms_key.evidence[0].policy).Statement[2].Condition.StringNotEquals["kms:ViaService"] == "s3.eu-west-1.amazonaws.com" && endswith(jsondecode(aws_kms_key.evidence[0].policy).Statement[3].Condition.StringNotLike["kms:EncryptionContext:aws:s3:arn"], "/analysis/v1/*")
    error_message = "The key policy must also deny legacy, direct and non-evidence cryptographic usage."
  }
  assert {
    condition     = length(jsondecode(aws_s3_bucket_policy.evidence[0].policy).Statement) == 5 && jsondecode(aws_s3_bucket_policy.evidence[0].policy).Statement[1].Condition.ArnNotEquals["aws:PrincipalArn"] == "arn:aws:iam::851725225123:role/reab-staging-classification-evidence"
    error_message = "Legacy application credentials must not read or write evidence objects."
  }
  assert {
    condition     = jsondecode(aws_s3_bucket_policy.evidence[0].policy).Statement[2].Condition.StringNotEquals["s3:x-amz-server-side-encryption"] == "aws:kms" && jsondecode(aws_s3_bucket_policy.evidence[0].policy).Statement[3].Condition.StringNotEquals["s3:x-amz-server-side-encryption-aws-kms-key-id"] == "arn:aws:kms:eu-west-1:851725225123:key/11111111-1111-1111-1111-111111111111"
    error_message = "Every upload must explicitly use the exact evidence KMS key."
  }
}
