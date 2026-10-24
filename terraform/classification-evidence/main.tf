terraform {
  required_version = ">= 1.14.3, < 2.0.0"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.0" }
  }
  backend "s3" {}
}

provider "aws" {
  region              = "eu-west-1"
  allowed_account_ids = ["851725225123"]
  default_tags {
    tags = { Project = "reab-classification-evidence", Environment = "staging", ManagedBy = "terraform" }
  }
}

variable "enabled" {
  description = "Create the reviewed staging evidence resources. Does not enable capture or AI calls."
  type        = bool
  default     = false
}

data "aws_eks_cluster" "existing" {
  count = var.enabled ? 1 : 0
  name  = "reab"
}

locals {
  bucket = "reab-staging-analysis-851725225123-eu-west-1"
  role   = "reab-staging-classification-evidence"
  prefix = "analysis/v1/"
  oidc   = var.enabled ? replace(data.aws_eks_cluster.existing[0].identity[0].oidc[0].issuer, "https://", "") : ""
}

resource "aws_s3_bucket" "evidence" {
  count         = var.enabled ? 1 : 0
  bucket        = local.bucket
  force_destroy = false
  lifecycle { prevent_destroy = true }
}

resource "aws_s3_bucket_public_access_block" "evidence" {
  count                   = var.enabled ? 1 : 0
  bucket                  = aws_s3_bucket.evidence[0].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "evidence" {
  count  = var.enabled ? 1 : 0
  bucket = aws_s3_bucket.evidence[0].id
  rule { object_ownership = "BucketOwnerEnforced" }
}

resource "aws_kms_key" "evidence" {
  count                   = var.enabled ? 1 : 0
  description             = "Staging classification frames and transcripts only"
  enable_key_rotation     = true
  deletion_window_in_days = 30
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Sid = "AccountKeyAdministration", Effect = "Allow", Principal = { AWS = "arn:aws:iam::851725225123:root" }, Action = "kms:*", Resource = "*" },
    { Sid = "OnlyEvidenceRoleMayUseKey", Effect = "Deny", Principal = "*", Action = ["kms:Encrypt", "kms:Decrypt", "kms:GenerateDataKey*", "kms:ReEncrypt*"], Resource = "*", Condition = { ArnNotEquals = { "aws:PrincipalArn" = aws_iam_role.evidence[0].arn } } },
    { Sid = "UseKeyThroughRegionalS3Only", Effect = "Deny", Principal = "*", Action = ["kms:Encrypt", "kms:Decrypt", "kms:GenerateDataKey*", "kms:ReEncrypt*"], Resource = "*", Condition = { StringNotEquals = { "kms:ViaService" = "s3.eu-west-1.amazonaws.com" } } },
    { Sid = "UseKeyForEvidenceObjectsOnly", Effect = "Deny", Principal = "*", Action = ["kms:Encrypt", "kms:Decrypt", "kms:GenerateDataKey*", "kms:ReEncrypt*"], Resource = "*", Condition = { StringNotLike = { "kms:EncryptionContext:aws:s3:arn" = "arn:aws:s3:::${local.bucket}/${local.prefix}*" } } }
  ] })
  lifecycle { prevent_destroy = true }
}

resource "aws_kms_alias" "evidence" {
  count         = var.enabled ? 1 : 0
  name          = "alias/reab-staging-classification-evidence"
  target_key_id = aws_kms_key.evidence[0].key_id
}

resource "aws_s3_bucket_server_side_encryption_configuration" "evidence" {
  count  = var.enabled ? 1 : 0
  bucket = aws_s3_bucket.evidence[0].id
  rule {
    # Keep KMS encryption context bound to each object, rather than the bucket.
    bucket_key_enabled = false
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.evidence[0].arn
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "evidence" {
  count  = var.enabled ? 1 : 0
  bucket = aws_s3_bucket.evidence[0].id
  rule {
    id     = "expire-analysis-including-orphans"
    status = "Enabled"
    filter { prefix = local.prefix }
    # Application reads expire after one hour. S3 rounds day-based lifecycle
    # expiry to UTC midnight and deletion is asynchronous: not a 24h guarantee.
    expiration { days = 1 }
    abort_incomplete_multipart_upload { days_after_initiation = 1 }
  }
}

resource "aws_iam_role" "evidence" {
  count                = var.enabled ? 1 : 0
  name                 = local.role
  max_session_duration = 3600
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect    = "Allow", Action = "sts:AssumeRoleWithWebIdentity",
    Principal = { Federated = "arn:aws:iam::851725225123:oidc-provider/${local.oidc}" },
    Condition = { StringEquals = {
      "${local.oidc}:aud" = "sts.amazonaws.com",
      "${local.oidc}:sub" = "system:serviceaccount:staging:classification-evidence"
    } }
  }] })
}

resource "aws_iam_role_policy" "evidence" {
  count = var.enabled ? 1 : 0
  role  = aws_iam_role.evidence[0].id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject", "s3:PutObjectTagging"], Resource = "${aws_s3_bucket.evidence[0].arn}/${local.prefix}*" },
    { Effect = "Allow", Action = ["kms:GenerateDataKey", "kms:Decrypt"], Resource = aws_kms_key.evidence[0].arn, Condition = {
      StringEquals = { "kms:ViaService" = "s3.eu-west-1.amazonaws.com" },
      StringLike   = { "kms:EncryptionContext:aws:s3:arn" = "${aws_s3_bucket.evidence[0].arn}/${local.prefix}*" }
    } }
  ] })
}

resource "aws_s3_bucket_policy" "evidence" {
  count  = var.enabled ? 1 : 0
  bucket = aws_s3_bucket.evidence[0].id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Sid = "RequireTLS", Effect = "Deny", Principal = "*", Action = "s3:*", Resource = [aws_s3_bucket.evidence[0].arn, "${aws_s3_bucket.evidence[0].arn}/*"], Condition = { Bool = { "aws:SecureTransport" = "false" } } },
    { Sid = "OnlyEvidenceRoleCanUseObjects", Effect = "Deny", Principal = "*", Action = "s3:*", Resource = "${aws_s3_bucket.evidence[0].arn}/*", Condition = { ArnNotEquals = { "aws:PrincipalArn" = aws_iam_role.evidence[0].arn } } },
    { Sid = "RequireKMSEncryption", Effect = "Deny", Principal = "*", Action = "s3:PutObject", Resource = "${aws_s3_bucket.evidence[0].arn}/*", Condition = { StringNotEquals = { "s3:x-amz-server-side-encryption" = "aws:kms" } } },
    { Sid = "RequireExactKMSKey", Effect = "Deny", Principal = "*", Action = "s3:PutObject", Resource = "${aws_s3_bucket.evidence[0].arn}/*", Condition = { StringNotEquals = { "s3:x-amz-server-side-encryption-aws-kms-key-id" = aws_kms_key.evidence[0].arn } } },
    { Sid = "RequireAnalysisPrefix", Effect = "Deny", Principal = "*", Action = "s3:*", NotResource = [aws_s3_bucket.evidence[0].arn, "${aws_s3_bucket.evidence[0].arn}/${local.prefix}*"] }
  ] })
}

output "activation" {
  value = var.enabled ? {
    bucket   = aws_s3_bucket.evidence[0].id
    kms_key  = aws_kms_key.evidence[0].arn
    role_arn = aws_iam_role.evidence[0].arn
  } : null
}
