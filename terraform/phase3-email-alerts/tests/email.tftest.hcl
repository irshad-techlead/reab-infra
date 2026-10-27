mock_provider "aws" {
  override_during = plan
  mock_data "aws_kms_key" {
    defaults = { arn = "arn:aws:kms:eu-west-1:851725225123:key/28c75997-a01e-4e3f-8584-2257dde4b43a" }
  }
  mock_resource "aws_sns_topic" {
    defaults = { arn = "arn:aws:sns:eu-west-1:851725225123:reab-phase3-staging-alerts" }
  }
}

run "disabled_creates_nothing" {
  command = plan
  assert {
    condition     = length(aws_sns_topic.phase3) == 0 && length(aws_sns_topic_policy.phase3) == 0 && length(aws_sns_topic_subscription.email) == 0 && length(aws_iam_role_policy.phase3_publish) == 0 && length(data.aws_kms_key.sns) == 0
    error_message = "Default configuration must create and discover nothing."
  }
}

run "only_requested_email_and_topic" {
  command = plan
  variables { enabled = true }
  assert {
    condition     = aws_sns_topic.phase3[0].name == "reab-phase3-staging-alerts" && aws_sns_topic.phase3[0].kms_master_key_id == data.aws_kms_key.sns[0].arn && aws_sns_topic_subscription.email[0].endpoint == "irshad.ansari@ulearna.com" && aws_sns_topic_subscription.email[0].protocol == "email" && output.activation.alert_rules_enabled == false
    error_message = "Use only the encrypted dedicated standard topic and selected email; activation remains separate."
  }
}

run "narrow_existing_identity_only" {
  command = plan
  variables { enabled = true }
  assert {
    condition     = aws_iam_role_policy.phase3_publish[0].role == "dashboard-staging-alertmanager" && jsondecode(aws_iam_role_policy.phase3_publish[0].policy).Statement[0].Resource == "arn:aws:sns:eu-west-1:851725225123:reab-phase3-staging-alerts" && jsondecode(aws_iam_role_policy.phase3_publish[0].policy).Statement[0].Action == "sns:Publish" && jsondecode(aws_iam_role_policy.phase3_publish[0].policy).Statement[1].Condition.StringEquals["kms:EncryptionContext:aws:sns:topicArn"] == "arn:aws:sns:eu-west-1:851725225123:reab-phase3-staging-alerts" && jsondecode(aws_iam_role_policy.phase3_publish[0].policy).Statement[1].Condition.StringEquals["kms:ViaService"] == "sns.eu-west-1.amazonaws.com"
    error_message = "Do not replace the shared role or extend encryption/publishing beyond the dedicated topic."
  }
}

run "no_public_or_nonmonitoring_publish" {
  command = plan
  variables { enabled = true }
  assert {
    condition     = jsondecode(aws_sns_topic_policy.phase3[0].policy).Statement[0].Principal.AWS == "arn:aws:iam::851725225123:root" && jsondecode(aws_sns_topic_policy.phase3[0].policy).Statement[1].Effect == "Deny" && jsondecode(aws_sns_topic_policy.phase3[0].policy).Statement[1].Condition.ArnNotEquals["aws:PrincipalArn"] == "arn:aws:iam::851725225123:role/dashboard-staging-alertmanager" && jsondecode(aws_sns_topic_policy.phase3[0].policy).Statement[2].Effect == "Deny" && jsondecode(aws_sns_topic_policy.phase3[0].policy).Statement[2].Condition.Bool["aws:SecureTransport"] == "false"
    error_message = "Only the monitoring publisher may send; reject insecure transport without public Allow rules."
  }
  assert {
    condition     = alltrue([for s in jsondecode(aws_sns_topic_policy.phase3[0].policy).Statement : alltrue([for a in flatten([s.Action]) : contains(["sns:GetTopicAttributes", "sns:SetTopicAttributes", "sns:AddPermission", "sns:RemovePermission", "sns:DeleteTopic", "sns:Subscribe", "sns:ListSubscriptionsByTopic", "sns:Publish"], a)])])
    error_message = "SNS topic policy actions must be explicit supported topic actions; wildcard actions are rejected by SNS."
  }
}
