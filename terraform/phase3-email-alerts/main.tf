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
    tags = { Project = "reab-phase3-alerts", Environment = "staging", ManagedBy = "terraform" }
  }
}

variable "enabled" {
  type        = bool
  default     = false
  description = "Create the requested staging-only email channel. Does not enable alert rules or tagging."
}

locals {
  topic_name = "reab-phase3-staging-alerts"
  topic_arn  = "arn:aws:sns:eu-west-1:851725225123:${local.topic_name}"
  recipient  = "irshad.ansari@ulearna.com"
  publisher  = "arn:aws:iam::851725225123:role/dashboard-staging-alertmanager"
  # SNS rejects wildcard actions in topic resource policies.
  topic_actions = ["sns:GetTopicAttributes", "sns:SetTopicAttributes", "sns:AddPermission", "sns:RemovePermission", "sns:DeleteTopic", "sns:Subscribe", "sns:ListSubscriptionsByTopic", "sns:Publish"]
}

data "aws_kms_key" "sns" {
  count  = var.enabled ? 1 : 0
  key_id = "alias/aws/sns"
}

resource "aws_sns_topic" "phase3" {
  count             = var.enabled ? 1 : 0
  name              = local.topic_name
  kms_master_key_id = data.aws_kms_key.sns[0].arn
}

resource "aws_sns_topic_policy" "phase3" {
  count = var.enabled ? 1 : 0
  arn   = aws_sns_topic.phase3[0].arn
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    {
      Sid       = "AccountAdministration", Effect = "Allow",
      Principal = { AWS = "arn:aws:iam::851725225123:root" },
      Action    = local.topic_actions,
      Resource  = local.topic_arn
    },
    {
      Sid       = "OnlyMonitoringMayPublish", Effect = "Deny", Principal = "*",
      Action    = "sns:Publish", Resource = local.topic_arn,
      Condition = { ArnNotEquals = { "aws:PrincipalArn" = local.publisher } }
    },
    {
      Sid       = "RequireTLS", Effect = "Deny", Principal = "*",
      Action    = local.topic_actions, Resource = local.topic_arn,
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }
  ] })
}

# Keep the existing role, trust policy and dashboard publishing policy intact.
resource "aws_iam_role_policy" "phase3_publish" {
  count = var.enabled ? 1 : 0
  name  = "reab-phase3-staging-sns-publish"
  role  = "dashboard-staging-alertmanager"
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Sid = "PublishOwnedTopic", Effect = "Allow", Action = "sns:Publish", Resource = local.topic_arn },
    {
      Sid    = "EncryptOwnedTopicThroughSNS", Effect = "Allow",
      Action = ["kms:GenerateDataKey", "kms:Decrypt"], Resource = data.aws_kms_key.sns[0].arn,
      Condition = { StringEquals = {
        "kms:ViaService"                         = "sns.eu-west-1.amazonaws.com",
        "kms:EncryptionContext:aws:sns:topicArn" = local.topic_arn
      } }
    }
  ] })
}

resource "aws_sns_topic_subscription" "email" {
  count      = var.enabled ? 1 : 0
  topic_arn  = aws_sns_topic.phase3[0].arn
  protocol   = "email"
  endpoint   = local.recipient
  depends_on = [aws_sns_topic_policy.phase3]
}

output "activation" {
  value = { topic_arn = var.enabled ? aws_sns_topic.phase3[0].arn : null, recipient = local.recipient, alert_rules_enabled = false }
}
