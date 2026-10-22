variable "enabled" {
  type        = bool
  default     = false
  description = "Defaults off. No billable resources until a reviewed plan explicitly enables this environment."
}
variable "environment" {
  type    = string
  default = "staging"
  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "Use staging or production."
  }
}
variable "private_subnet_id" {
  type    = string
  default = ""
}
variable "create_node" {
  type    = bool
  default = false
}
variable "temporary_staging_node" {
  type        = bool
  default     = false
  description = "Explicitly use the one budgeted analytics node for staging when spare general compute is unavailable. Retire it before production compute is created."
}
variable "create_endpoint" {
  type    = bool
  default = false
}
variable "endpoint_id" {
  type    = string
  default = ""
}
variable "alarm_topic_arn" {
  type    = string
  default = ""
}
