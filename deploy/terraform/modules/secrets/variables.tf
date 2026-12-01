variable "name" {
  description = "Name prefix (e.g. eximflow-in-1). Secrets are named <name>/<key>, the KMS alias alias/<name>."
  type        = string
}

variable "secrets" {
  description = "Secrets to create, as key => description. Only the shells: values are set elsewhere."
  type        = map(string)
}

variable "recovery_window_in_days" {
  description = "Days a deleted secret can be restored (0 deletes immediately; never use 0 in production)."
  type        = number
  default     = 30
}
