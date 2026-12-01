variable "name" {
  type = string
}

variable "mode" {
  description = "managed (Qdrant Cloud, in-region) or self_hosted (EC2 + EBS in the cell VPC)."
  type        = string
  default     = "managed"

  validation {
    condition     = contains(["managed", "self_hosted"], var.mode)
    error_message = "Mode must be managed or self_hosted."
  }
}

variable "managed_url" {
  description = "Qdrant Cloud cluster URL (https://<id>.<region>.aws.cloud.qdrant.io:6333). TODO(verify) the URL format and that the region is offered."
  type        = string
  default     = null
}

variable "vpc_id" {
  type = string
}

variable "subnet_ids" {
  description = "Private subnets; self_hosted uses the first one."
  type        = list(string)
}

variable "allowed_security_group_ids" {
  type = list(string)
}

variable "kms_key_arn" {
  type = string
}

variable "instance_type" {
  description = "Graviton, memory-optimised: Qdrant keeps HNSW graphs in RAM."
  type        = string
  default     = "r7g.large"
}

variable "data_volume_size_gb" {
  type    = number
  default = 100
}

variable "qdrant_image" {
  description = "Same pin as docker-compose.yml so local and cells match."
  type        = string
  default     = "qdrant/qdrant:v1.20.2"
}
