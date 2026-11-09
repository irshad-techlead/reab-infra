mock_provider "aws" {
  mock_data "aws_eks_cluster" {
    defaults = {
      name       = "reab"
      version    = "1.35"
      vpc_config = [{ vpc_id = "vpc-0599509244ac5dab8", cluster_security_group_id = "sg-0ce7e24ab11b026f2" }]
      identity   = [{ oidc = [{ issuer = "https://oidc.eks.eu-west-1.amazonaws.com/id/FIXTURE" }] }]
    }
  }
  mock_data "aws_caller_identity" { defaults = { account_id = "851725225123" } }
  mock_data "aws_eks_node_groups" { defaults = { names = ["default-fixture", "search-staging", "search-production"] } }
  mock_data "aws_subnet" { defaults = { vpc_id = "vpc-0599509244ac5dab8", map_public_ip_on_launch = false } }
  mock_data "aws_security_group" { defaults = { vpc_id = "vpc-0599509244ac5dab8" } }
  mock_resource "aws_sqs_queue" { defaults = { arn = "arn:aws:sqs:eu-west-1:851725225123:fixture", url = "https://sqs.eu-west-1.amazonaws.com/851725225123/fixture" } }
}

run "disabled_is_free" {
  command = plan
  assert {
    condition     = length(aws_eks_node_group.analytics) == 0 && length(aws_sqs_queue.events) == 0 && length(aws_secretsmanager_secret.workload) == 0 && length(aws_sns_topic.alerts) == 0
    error_message = "Default configuration must not provision nodes, queues or secrets."
  }
}
run "budget_observer_is_staging_only_and_cannot_mutate_resources" {
  command = plan
  variables {
    enabled           = true
    environment       = "staging"
    private_subnet_id = "subnet-0e09c590a3682f807"
  }
  assert {
    condition = (length(aws_iam_role.budget) == 1 && aws_iam_role.budget[0].name == "dashboard-staging-budget" &&
      toset(flatten([for s in jsondecode(aws_iam_role_policy.budget[0].policy).Statement : s.Action])) ==
    toset(["ce:GetCostAndUsage", "ec2:DescribeInstances", "ec2:DescribeVolumes", "ec2:DescribeSnapshots"]))
    error_message = "Renewal must use only the staging read-only billing/inventory role."
  }
}
run "staging_does_not_add_compute" {
  command = plan
  variables {
    enabled           = true
    environment       = "staging"
    private_subnet_id = "subnet-0e09c590a3682f807"
  }
  assert {
    condition     = length(aws_eks_node_group.analytics) == 0 && length(aws_sqs_queue.events) == 2 && length(aws_sqs_queue.dead) == 2
    error_message = "Staging must use existing compute and isolated client/core queues."
  }
  assert {
    condition     = alltrue([for q in aws_sqs_queue.events : q.sqs_managed_sse_enabled && q.message_retention_seconds == 604800])
    error_message = "Source queues must be encrypted with seven-day retention."
  }
  assert {
    condition     = alltrue([for q in aws_sqs_queue.dead : q.message_retention_seconds == 1209600])
    error_message = "Dead letters must outlive the source queue."
  }
  assert {
    condition     = length(aws_sns_topic.alerts) == 1 && length(aws_sns_topic_subscription.email) == 0
    error_message = "Create the requested new channel without inventing a recipient."
  }
}

run "production_observer_is_opted_in_and_environment_scoped" {
  command = plan
  variables {
    enabled                           = true
    environment                       = "production"
    private_subnet_id                 = "subnet-0a5352eaa4a5afc57"
    production_budget_renewal_enabled = true
  }
  assert {
    condition = (length(aws_iam_role.budget) == 1 && aws_iam_role.budget[0].name == "dashboard-production-budget" &&
      contains(keys(aws_secretsmanager_secret.workload), "budget") &&
      strcontains(aws_iam_role.budget[0].assume_role_policy, "system:serviceaccount:dashboard-analytics-production:budget") &&
      toset(flatten([for s in jsondecode(aws_iam_role_policy.budget[0].policy).Statement : s.Action])) ==
    toset(["ce:GetCostAndUsage", "ec2:DescribeInstances", "ec2:DescribeVolumes", "ec2:DescribeSnapshots"]))
    error_message = "Production budget observation must be explicitly opted in, namespace scoped and read-only."
  }
}

run "production_observer_remains_off_by_default" {
  command = plan
  variables {
    enabled           = true
    environment       = "production"
    private_subnet_id = "subnet-0a5352eaa4a5afc57"
  }
  assert {
    condition     = length(aws_iam_role.budget) == 0 && !contains(keys(aws_secretsmanager_secret.workload), "budget")
    error_message = "Generic production resources cannot silently enable cost renewal."
  }
}
run "production_has_one_bounded_node" {
  command = plan
  variables {
    enabled           = true
    environment       = "production"
    private_subnet_id = "subnet-0e09c590a3682f807"
    create_node       = true
    create_endpoint   = true
  }
  assert {
    condition     = length(aws_eks_node_group.analytics) == 1 && aws_eks_node_group.analytics[0].scaling_config[0].max_size == 1
    error_message = "The budget pilot cannot automatically add more nodes."
  }
  assert {
    condition     = length(aws_eks_node_group.analytics[0].instance_types) == 1 && contains(aws_eks_node_group.analytics[0].instance_types, "r6i.large") && aws_launch_template.analytics[0].block_device_mappings[0].ebs[0].encrypted
    error_message = "Unexpected node class or unencrypted root volume."
  }
}
run "staging_node_is_rejected" {
  command = plan
  variables {
    enabled           = true
    environment       = "staging"
    private_subnet_id = "subnet-0e09c590a3682f807"
    create_node       = true
  }
  expect_failures = [aws_eks_node_group.analytics]
}

run "explicit_staging_node_uses_the_single_budget_slot" {
  command = plan
  variables {
    enabled                = true
    environment            = "staging"
    private_subnet_id      = "subnet-0a5352eaa4a5afc57"
    create_node            = true
    temporary_staging_node = true
  }
  assert {
    condition     = length(aws_eks_node_group.analytics) == 1 && aws_eks_node_group.analytics[0].scaling_config[0].max_size == 1
    error_message = "Temporary staging validation cannot add more than the one budgeted node."
  }
}

run "second_environment_node_is_rejected" {
  command = plan
  variables {
    enabled                = true
    environment            = "staging"
    private_subnet_id      = "subnet-0a5352eaa4a5afc57"
    create_node            = true
    temporary_staging_node = true
  }
  override_data {
    target = data.aws_eks_node_groups.existing
    values = { names = ["dashboard-production"] }
  }
  expect_failures = [aws_eks_node_group.analytics]
}

run "connectivity_uses_only_reviewed_private_ports" {
  command = plan
  variables {
    enabled                            = true
    environment                        = "production"
    private_subnet_id                  = "subnet-0a5352eaa4a5afc57"
    create_node                        = true
    application_node_security_group_id = "sg-07a8d751c5429e517"
  }
  assert {
    condition     = length(aws_vpc_security_group_ingress_rule.dns) == 2 && alltrue([for r in aws_vpc_security_group_ingress_rule.dns : r.from_port == 53 && r.to_port == 53])
    error_message = "CoreDNS connectivity may add only TCP/UDP 53."
  }
  assert {
    condition     = length(aws_vpc_security_group_ingress_rule.dashboard_dependencies) == 6 && alltrue([for r in aws_vpc_security_group_ingress_rule.dashboard_dependencies : contains([3011, 3306, 6379, 8443, 9100, 10250], r.from_port) && r.from_port == r.to_port && r.ip_protocol == "tcp" && r.referenced_security_group_id == "sg-07a8d751c5429e517"])
    error_message = "Do not open ranges, public sources or raw ClickHouse to general nodes."
  }
}

run "foreign_vpc_connectivity_is_rejected" {
  command = plan
  variables {
    enabled                            = true
    environment                        = "production"
    private_subnet_id                  = "subnet-0a5352eaa4a5afc57"
    create_node                        = true
    application_node_security_group_id = "sg-07a8d751c5429e517"
  }
  override_data {
    target = data.aws_security_group.application_nodes[0]
    values = { vpc_id = "vpc-00000000000000000" }
  }
  expect_failures = [aws_vpc_security_group_ingress_rule.dns]
}
