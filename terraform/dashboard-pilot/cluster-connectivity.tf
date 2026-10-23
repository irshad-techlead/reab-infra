variable "application_node_security_group_id" {
  type        = string
  default     = ""
  description = "Reviewed existing general-node SG, for DNS and explicit private dashboard/monitoring ports."
  validation {
    condition     = var.application_node_security_group_id == "" || can(regex("^sg-[a-f0-9]+$", var.application_node_security_group_id))
    error_message = "Use a reviewed SG identifier."
  }
}

data "aws_security_group" "application_nodes" {
  count = var.enabled && var.create_node && var.application_node_security_group_id != "" ? 1 : 0
  id    = var.application_node_security_group_id
}

# The existing general-node SG permits DNS from itself, not arbitrary new node
# identities. Add only DNS from this analytics identity; do not attach the broad
# general-node SG to the analytics node or change any existing rule.
resource "aws_vpc_security_group_ingress_rule" "dns" {
  for_each                     = var.enabled && var.create_node && var.application_node_security_group_id != "" ? toset(["tcp", "udp"]) : toset([])
  security_group_id            = var.application_node_security_group_id
  referenced_security_group_id = aws_security_group.analytics_identity[0].id
  ip_protocol                  = each.key
  from_port                    = 53
  to_port                      = 53
  description                  = "Dashboard analytics node to existing CoreDNS"
  lifecycle {
    precondition {
      condition     = data.aws_security_group.application_nodes[0].vpc_id == data.aws_eks_cluster.existing.vpc_config[0].vpc_id
      error_message = "DNS connectivity must stay inside the existing EKS VPC."
    }
  }
}

# Layer 4 admission. Enforced namespace policies remain a release gate for
# narrowing these node-level paths to the backend, gateway and monitoring pods.
resource "aws_vpc_security_group_ingress_rule" "dashboard_dependencies" {
  for_each                     = var.enabled && var.create_node && var.application_node_security_group_id != "" ? toset(["3011", "3306", "6379", "8443", "9100", "10250"]) : toset([])
  security_group_id            = aws_security_group.analytics_identity[0].id
  referenced_security_group_id = var.application_node_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = tonumber(each.key)
  to_port                      = tonumber(each.key)
  description                  = "Private dashboard dependency or monitoring port from general nodes"
}
