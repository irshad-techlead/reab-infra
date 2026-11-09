# Alarm payloads contain operational metadata only. The new channel stays in
# this AWS account. Email delivery requires the subscriber's confirmation.
resource "aws_sns_topic" "alerts" {
  count = var.enabled && var.alarm_topic_arn == "" ? 1 : 0
  name  = "${local.prefix}-alerts"
}

locals {
  alarm_destination = var.alarm_topic_arn != "" ? var.alarm_topic_arn : try(aws_sns_topic.alerts[0].arn, "")
  # SNS topic policies require topic-scoped actions, rather than sns:*.
  topic_actions = ["sns:GetTopicAttributes", "sns:SetTopicAttributes", "sns:AddPermission", "sns:RemovePermission", "sns:DeleteTopic", "sns:Subscribe", "sns:ListSubscriptionsByTopic", "sns:Publish"]
}

resource "aws_sns_topic_policy" "alerts" {
  count = length(aws_sns_topic.alerts)
  arn   = aws_sns_topic.alerts[0].arn
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    {
      Sid    = "AccountOwner", Effect = "Allow", Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root" },
      Action = local.topic_actions, Resource = aws_sns_topic.alerts[0].arn
    },
    {
      Sid    = "DashboardAlarms", Effect = "Allow", Principal = { Service = "cloudwatch.amazonaws.com" },
      Action = "sns:Publish", Resource = aws_sns_topic.alerts[0].arn,
      Condition = {
        StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id },
        ArnLike      = { "aws:SourceArn" = "arn:aws:cloudwatch:eu-west-1:${data.aws_caller_identity.current.account_id}:alarm:${local.prefix}-*" }
      }
    },
    {
      Sid       = "RequireTLS", Effect = "Deny", Principal = "*", Action = local.topic_actions, Resource = aws_sns_topic.alerts[0].arn,
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }
  ] })
}

variable "alert_email" {
  type        = string
  default     = ""
  description = "Optional explicitly approved alert recipient. Subscription remains pending until they confirm it."
  validation {
    condition     = var.alert_email == "" || can(regex("^[^ @]+@[^ @]+\\.[^ @]+$", var.alert_email))
    error_message = "Use a valid alert recipient or leave empty while the destination is being agreed."
  }
}

resource "aws_sns_topic_subscription" "email" {
  count     = var.enabled && var.alert_email != "" ? 1 : 0
  topic_arn = local.alarm_destination
  protocol  = "email"
  endpoint  = var.alert_email
}

output "alert_topic_arn" {
  value = local.alarm_destination
}

variable "configure_alertmanager" {
  type        = bool
  default     = false
  description = "Create a staging-only SNS publishing role for the existing monitoring Alertmanager."
}

variable "additional_alertmanager_topic_arns" {
  type        = list(string)
  default     = []
  description = "Add only the production dashboard topic to the existing shared monitoring identity; preserve staging publication."
  validation {
    condition     = length(var.additional_alertmanager_topic_arns) <= 1 && alltrue([for arn in var.additional_alertmanager_topic_arns : arn == "arn:aws:sns:eu-west-1:851725225123:dashboard-production-alerts"])
    error_message = "Only the exact production dashboard SNS topic is an allowed extension."
  }
}

resource "aws_iam_role" "alertmanager" {
  count = var.enabled && var.configure_alertmanager ? 1 : 0
  name  = "${local.prefix}-alertmanager"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect    = "Allow", Action = "sts:AssumeRoleWithWebIdentity",
    Principal = { Federated = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:oidc-provider/${local.oidc}" },
    Condition = { StringEquals = { "${local.oidc}:aud" = "sts.amazonaws.com", "${local.oidc}:sub" = "system:serviceaccount:monitoring:kube-prometheus-stack-alertmanager" } }
  }] })
  lifecycle {
    precondition {
      condition     = var.environment == "staging"
      error_message = "The shared monitoring SA has one IRSA identity. Review and extend its SNS policy before adding production topics; do not replace it with a second role."
    }
  }
}

resource "aws_iam_role_policy" "alertmanager" {
  count  = length(aws_iam_role.alertmanager)
  role   = aws_iam_role.alertmanager[0].id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Action = "sns:Publish", Resource = concat([local.alarm_destination], var.additional_alertmanager_topic_arns) }] })
}
