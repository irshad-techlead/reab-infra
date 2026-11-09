terraform {
  required_version = ">= 1.14.3, < 2.0.0"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.0" }
  }
}

provider "aws" {
  region              = "eu-west-1"
  allowed_account_ids = ["851725225123"]
  default_tags { tags = { Project = "dashboard-pilot", Environment = var.environment, ManagedBy = "terraform" } }
}

# Separate state from the legacy VPC/cluster root. This module never manages or
# replaces application nodes, RDS, Redis, NAT gateways or the EKS control plane.
data "aws_eks_cluster" "existing" { name = "reab" }
data "aws_eks_node_groups" "existing" { cluster_name = "reab" }
data "aws_caller_identity" "current" {}
data "aws_subnet" "analytics" {
  count = var.enabled ? 1 : 0
  id    = var.private_subnet_id
}

locals {
  prefix    = "dashboard-${var.environment}"
  namespace = "dashboard-analytics-${var.environment}"
  oidc      = replace(data.aws_eks_cluster.existing.identity[0].oidc[0].issuer, "https://", "")
  lanes     = var.enabled ? toset(["client", "core"]) : toset([])
  roles     = var.enabled ? toset(["collector", "processor", "relay"]) : toset([])
}

resource "aws_sqs_queue" "dead" {
  for_each                  = local.lanes
  name                      = "${local.prefix}-${each.key}-dead"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "events" {
  for_each                   = local.lanes
  name                       = "${local.prefix}-${each.key}"
  message_retention_seconds  = 604800
  visibility_timeout_seconds = 120
  receive_wait_time_seconds  = 20
  max_message_size           = 2048
  sqs_managed_sse_enabled    = true
  redrive_policy             = jsonencode({ deadLetterTargetArn = aws_sqs_queue.dead[each.key].arn, maxReceiveCount = 10 })
}

resource "aws_sqs_queue_redrive_allow_policy" "dead" {
  for_each             = local.lanes
  queue_url            = aws_sqs_queue.dead[each.key].id
  redrive_allow_policy = jsonencode({ redrivePermission = "byQueue", sourceQueueArns = [aws_sqs_queue.events[each.key].arn] })
}

resource "aws_iam_role" "workload" {
  for_each = local.roles
  name     = "${local.prefix}-${each.key}"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect    = "Allow", Action = "sts:AssumeRoleWithWebIdentity",
    Principal = { Federated = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:oidc-provider/${local.oidc}" },
    Condition = { StringEquals = {
      "${local.oidc}:aud" = "sts.amazonaws.com",
      "${local.oidc}:sub" = "system:serviceaccount:${local.namespace}:${each.key}"
    } }
  }] })
}

resource "aws_iam_role_policy" "queue" {
  for_each = local.roles
  role     = aws_iam_role.workload[each.key].id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect   = "Allow",
    Action   = each.key == "processor" ? ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:ChangeMessageVisibility", "sqs:GetQueueAttributes", "sqs:SendMessage"] : ["sqs:SendMessage"],
    Resource = each.key == "processor" ? [for q in aws_sqs_queue.events : q.arn] : [aws_sqs_queue.events[each.key == "relay" ? "core" : "client"].arn]
  }] })
}

resource "aws_security_group" "endpoint" {
  count       = var.enabled && var.create_endpoint ? 1 : 0
  name_prefix = "${local.prefix}-sqs-"
  vpc_id      = data.aws_eks_cluster.existing.vpc_config[0].vpc_id
  ingress {
    from_port       = 443
    to_port         = 443
    protocol        = "tcp"
    security_groups = [data.aws_eks_cluster.existing.vpc_config[0].cluster_security_group_id]
  }
}

resource "aws_vpc_endpoint" "sqs" {
  count               = var.enabled && var.create_endpoint ? 1 : 0
  vpc_id              = data.aws_eks_cluster.existing.vpc_config[0].vpc_id
  service_name        = "com.amazonaws.eu-west-1.sqs"
  vpc_endpoint_type   = "Interface"
  private_dns_enabled = true
  subnet_ids          = [var.private_subnet_id]
  security_group_ids  = [aws_security_group.endpoint[0].id]
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect    = "Allow", Principal = "*", Action = "sqs:*",
    Resource  = [for env in ["staging", "production"] : "arn:aws:sqs:eu-west-1:${data.aws_caller_identity.current.account_id}:dashboard-${env}-*"],
    Condition = { StringEquals = { "aws:PrincipalAccount" = data.aws_caller_identity.current.account_id } }
  }] })
  lifecycle {
    precondition {
      condition     = data.aws_subnet.analytics[0].vpc_id == data.aws_eks_cluster.existing.vpc_config[0].vpc_id && !data.aws_subnet.analytics[0].map_public_ip_on_launch
      error_message = "Choose a private subnet in the existing EKS VPC."
    }
  }
}

resource "aws_sqs_queue_policy" "events" {
  for_each  = local.lanes
  queue_url = aws_sqs_queue.events[each.key].id
  policy = jsonencode({ Version = "2012-10-17", Statement = concat([
    { Sid = "RequireTLS", Effect = "Deny", Principal = "*", Action = "sqs:*", Resource = aws_sqs_queue.events[each.key].arn,
    Condition = { Bool = { "aws:SecureTransport" = "false" } } }
    ], var.endpoint_id != "" || var.create_endpoint ? [{
      Sid       = "WorkloadThroughEndpoint", Effect = "Deny", Principal = "*",
      Action    = ["sqs:SendMessage", "sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:ChangeMessageVisibility"],
      Resource  = aws_sqs_queue.events[each.key].arn,
      Condition = { StringNotEquals = { "aws:sourceVpce" = var.create_endpoint ? aws_vpc_endpoint.sqs[0].id : var.endpoint_id } }
  }] : []) })
}

resource "aws_cloudwatch_metric_alarm" "dead" {
  for_each            = local.lanes
  alarm_name          = "${local.prefix}-${each.key}-dead-letter"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  dimensions          = { QueueName = aws_sqs_queue.dead[each.key].name }
  alarm_actions       = [local.alarm_destination]
  ok_actions          = [local.alarm_destination]
  treat_missing_data  = "notBreaching"
}

resource "aws_cloudwatch_metric_alarm" "lag" {
  for_each            = local.lanes
  alarm_name          = "${local.prefix}-${each.key}-processing-lag"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateAgeOfOldestMessage"
  statistic           = "Maximum"
  period              = var.environment == "production" ? 60 : 300
  evaluation_periods  = 2
  threshold           = var.environment == "production" ? 300 : 3600
  comparison_operator = "GreaterThanThreshold"
  dimensions          = { QueueName = aws_sqs_queue.events[each.key].name }
  alarm_actions       = [local.alarm_destination]
  ok_actions          = [local.alarm_destination]
  treat_missing_data  = "notBreaching"
}

resource "aws_iam_role" "node" {
  count              = var.enabled && var.create_node ? 1 : 0
  name               = "${local.prefix}-node"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Principal = { Service = "ec2.amazonaws.com" }, Action = "sts:AssumeRole" }] })
}
resource "aws_iam_role_policy_attachment" "node" {
  for_each   = var.enabled && var.create_node ? toset(["AmazonEKSWorkerNodePolicy", "AmazonEC2ContainerRegistryReadOnly", "AmazonEKS_CNI_Policy"]) : toset([])
  role       = aws_iam_role.node[0].name
  policy_arn = "arn:aws:iam::aws:policy/${each.key}"
}
resource "aws_launch_template" "analytics" {
  count                  = var.enabled && var.create_node ? 1 : 0
  name_prefix            = "${local.prefix}-"
  vpc_security_group_ids = [data.aws_eks_cluster.existing.vpc_config[0].cluster_security_group_id, aws_security_group.analytics_identity[0].id]
  tag_specifications {
    resource_type = "instance"
    tags          = { Project = "dashboard-pilot", Environment = var.environment }
  }
  tag_specifications {
    resource_type = "volume"
    tags          = { Project = "dashboard-pilot", Environment = var.environment }
  }
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }
  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      volume_size           = 40
      volume_type           = "gp3"
      encrypted             = true
      delete_on_termination = true
    }
  }
}
resource "aws_eks_node_group" "analytics" {
  count           = var.enabled && var.create_node ? 1 : 0
  cluster_name    = data.aws_eks_cluster.existing.name
  node_group_name = local.prefix
  node_role_arn   = aws_iam_role.node[0].arn
  subnet_ids      = [var.private_subnet_id]
  instance_types  = ["r6i.large"]
  capacity_type   = "ON_DEMAND"
  ami_type        = "AL2023_x86_64_STANDARD"
  version         = data.aws_eks_cluster.existing.version
  scaling_config {
    desired_size = 1
    min_size     = 1
    max_size     = 1
  }
  update_config { max_unavailable = 1 }
  launch_template {
    id      = aws_launch_template.analytics[0].id
    version = aws_launch_template.analytics[0].latest_version
  }
  labels = { workload = "dashboard-analytics", "analytics-environment" = var.environment }
  taint {
    key    = "workload"
    value  = "dashboard-analytics"
    effect = "NO_SCHEDULE"
  }
  depends_on = [aws_iam_role_policy_attachment.node]
  lifecycle {
    precondition {
      condition     = var.environment == "production" || var.temporary_staging_node
      error_message = "A staging node requires an explicit allocation of the single budgeted analytics node."
    }
    precondition {
      condition     = length([for name in data.aws_eks_node_groups.existing.names : name if startswith(name, "dashboard-") && name != local.prefix]) == 0
      error_message = "Another dashboard node group exists. Retire it before using the one-node budget in this environment."
    }
  }
}

output "queue_urls" { value = { for lane, queue in aws_sqs_queue.events : lane => queue.url } }
output "workload_roles" { value = { for role, value in aws_iam_role.workload : role => value.arn } }
output "sqs_endpoint_id" { value = try(aws_vpc_endpoint.sqs[0].id, var.endpoint_id) }
