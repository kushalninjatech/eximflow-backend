variable "bucket_name" {
  description = "Globally unique bucket name, e.g. eximflow-in-1-documents-<account id>."
  type        = string
}

variable "kms_key_arn" {
  description = "Cell CMK used for SSE-KMS."
  type        = string
}

variable "noncurrent_version_retention_days" {
  description = "How long overwritten/deleted object versions are kept (recovery window for storage)."
  type        = number
  default     = 90
}

variable "transition_to_ia_days" {
  description = "Move current objects to Standard-IA after this many days; null keeps everything in Standard."
  type        = number
  default     = 90
}

variable "cors_allowed_origins" {
  description = "Web app origins allowed to use signed URLs from the browser (e.g. https://app.eximflow.online)."
  type        = list(string)
  default     = []
}
