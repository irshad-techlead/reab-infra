variable "production_budget_renewal_enabled" {
  type        = bool
  default     = false
  description = "Explicitly provision the production observer for the reviewed one-node/34-GiB-data footprint."
}

# Fresh observations only. No EC2, queue, database, secret or account mutations.
# CE requires Resource="*"; the queried cost tag and footprint are validated by
# the job. This identity cannot use or change the backup role.
resource "aws_iam_role" "budget" {
  count = var.enabled && (var.environment == "staging" || var.production_budget_renewal_enabled) ? 1 : 0
  name  = "${local.prefix}-budget"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect    = "Allow", Action = "sts:AssumeRoleWithWebIdentity",
    Principal = { Federated = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:oidc-provider/${local.oidc}" },
    Condition = { StringEquals = {
      "${local.oidc}:aud" = "sts.amazonaws.com",
      "${local.oidc}:sub" = "system:serviceaccount:${local.namespace}:budget"
    } }
  }] })
}
resource "aws_iam_role_policy" "budget" {
  count = length(aws_iam_role.budget)
  role  = aws_iam_role.budget[0].id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["ce:GetCostAndUsage"], Resource = "*" },
    { Effect = "Allow", Action = ["ec2:DescribeInstances", "ec2:DescribeVolumes", "ec2:DescribeSnapshots"], Resource = "*",
    Condition = { StringEquals = { "aws:RequestedRegion" = "eu-west-1" } } }
  ] })
}
