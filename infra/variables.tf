variable "region" {
  description = "Region for the provider. IAM is global, so this only affects the API endpoint."
  type        = string
  default     = "eu-west-3"
}

variable "role_name" {
  description = "Name of the read-only role the MCP server assumes."
  type        = string
  default     = "cloudops-mcp-readonly"
}

variable "trusted_principal_arns" {
  description = "IAM principals allowed to assume the role. Empty = the identity that runs terraform apply."
  type        = list(string)
  default     = []
}

variable "max_session_duration" {
  description = "Maximum session length in seconds."
  type        = number
  default     = 3600
}
