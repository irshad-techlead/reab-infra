variable "backup_role_enabled" {
  type    = bool
  default = false
}
variable "analytics_data_volume_ids" {
  type    = list(string)
  default = []
  validation {
    condition     = length(var.analytics_data_volume_ids) <= 3 && alltrue([for id in var.analytics_data_volume_ids : can(regex("^vol-[a-f0-9]+$", id))])
    error_message = "Only the three isolated analytics data volume IDs are allowed."
  }
}
resource "aws_iam_role" "backup" {
  count = var.enabled && var.backup_role_enabled ? 1 : 0
  name  = "${local.prefix}-backup"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect    = "Allow", Action = "sts:AssumeRoleWithWebIdentity",
    Principal = { Federated = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:oidc-provider/${local.oidc}" },
    Condition = { StringEquals = { "${local.oidc}:aud" = "sts.amazonaws.com", "${local.oidc}:sub" = "system:serviceaccount:${local.namespace}:backup" } }
  }] })
  lifecycle {
    precondition {
      condition     = length(var.analytics_data_volume_ids) == 3
      error_message = "Bind and inspect the three PVCs before enabling backup IAM. Never grant access to application volumes."
    }
  }
}
resource "aws_iam_role_policy" "backup" {
  count = var.enabled && var.backup_role_enabled ? 1 : 0
  role  = aws_iam_role.backup[0].name
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["ec2:DescribeVolumes", "ec2:DescribeSnapshots"], Resource = "*" },
    { Effect = "Allow", Action = "ec2:CreateSnapshot", Resource = [for id in var.analytics_data_volume_ids : "arn:aws:ec2:eu-west-1:${data.aws_caller_identity.current.account_id}:volume/${id}"] },
    { Effect = "Allow", Action = "ec2:CreateSnapshot", Resource = "arn:aws:ec2:eu-west-1::snapshot/*", Condition = { StringEquals = { "aws:RequestTag/Project" = "dashboard-pilot", "aws:RequestTag/BackupNamespace" = local.namespace } } },
    { Effect = "Allow", Action = "ec2:CreateTags", Resource = "arn:aws:ec2:eu-west-1::snapshot/*", Condition = { StringEquals = { "ec2:CreateAction" = "CreateSnapshot" } } },
    { Effect = "Allow", Action = "ec2:DeleteSnapshot", Resource = "arn:aws:ec2:eu-west-1::snapshot/*", Condition = { StringEquals = { "ec2:ResourceTag/Project" = "dashboard-pilot", "ec2:ResourceTag/BackupNamespace" = local.namespace } } }
  ] })
}
