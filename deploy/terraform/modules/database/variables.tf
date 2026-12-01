variable "name" {
  description = "Instance identifier and name prefix, e.g. eximflow-in-1."
  type        = string
}

variable "vpc_id" {
  type = string
}

variable "subnet_ids" {
  description = "Private subnets in at least two AZs (Multi-AZ)."
  type        = list(string)
}

variable "allowed_security_group_ids" {
  description = "Security groups allowed to reach Postgres on 5432 (the app tasks, the migrate task)."
  type        = list(string)
}

variable "kms_key_arn" {
  description = "Cell CMK for storage, Performance Insights and the master-user secret."
  type        = string
}

variable "engine_version" {
  description = "PostgreSQL 16 version. TODO(verify): the newest 16.x minor RDS offers in the region."
  type        = string
  default     = "16"
}

variable "instance_class" {
  description = "Graviton burstable for a first small cell; move to db.m7g/r7g under real load."
  type        = string
  default     = "db.t4g.medium"
}

variable "allocated_storage_gb" {
  type    = number
  default = 50
}

variable "max_allocated_storage_gb" {
  description = "Storage autoscaling ceiling."
  type        = number
  default     = 500
}

variable "backup_retention_days" {
  description = "Automated backups and PITR window. 35 is the RDS maximum."
  type        = number
  default     = 35

  validation {
    condition     = var.backup_retention_days >= 7 && var.backup_retention_days <= 35
    error_message = "Keep between 7 and 35 days (BUILD_PROMPT §14: PITR on Postgres)."
  }
}

variable "backup_window" {
  description = "UTC. 21:00-22:00 UTC is 02:30-03:30 IST, quiet for an India-first cell."
  type        = string
  default     = "21:00-22:00"
}

variable "maintenance_window" {
  type    = string
  default = "sun:22:30-sun:23:30"
}

variable "ca_cert_identifier" {
  description = "Server certificate CA. TODO(verify) the current default CA for new instances."
  type        = string
  default     = "rds-ca-rsa2048-g1"
}
