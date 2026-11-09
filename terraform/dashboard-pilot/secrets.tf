# Metadata only. Populate versions through the approved secret manager workflow;
# passwords and private keys never belong in Terraform state or manifests.
resource "aws_secretsmanager_secret" "workload" {
  for_each                = var.enabled ? toset(concat(["clickhouse", "report-db", "analytics-state", "collector", "processor", "worker", "relay", "api", "privacy"], var.environment == "staging" || var.production_budget_renewal_enabled ? ["budget"] : [], var.environment == "production" && var.production_budget_renewal_enabled ? ["history"] : [])) : toset([])
  name                    = "${var.environment}/dashboard/${each.key}"
  recovery_window_in_days = 7
}
