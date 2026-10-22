variable "outbox_rds_security_group_id" {
  type        = string
  default     = ""
  description = "Optional reviewed RDS SG. Only a production analytics node identity may be added; staging reuses existing permitted compute."
}
resource "aws_security_group" "analytics_identity" {
  count       = var.enabled && var.create_node ? 1 : 0
  name_prefix = "${local.prefix}-node-identity-"
  vpc_id      = data.aws_eks_cluster.existing.vpc_config[0].vpc_id
  description = "Dedicated identity for the analytics node; cluster SG retains EKS connectivity"
}
resource "aws_vpc_security_group_ingress_rule" "outbox" {
  count                        = var.enabled && var.create_node && var.outbox_rds_security_group_id != "" ? 1 : 0
  security_group_id            = var.outbox_rds_security_group_id
  referenced_security_group_id = aws_security_group.analytics_identity[0].id
  ip_protocol                  = "tcp"
  from_port                    = 3306
  to_port                      = 3306
  description                  = "Restricted dashboard outbox relay from the dedicated analytics node"
}
