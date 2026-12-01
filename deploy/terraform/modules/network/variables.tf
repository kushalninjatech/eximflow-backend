variable "name" {
  description = "Name prefix for every resource, e.g. eximflow-in-1."
  type        = string
}

variable "vpc_cidr" {
  description = "VPC CIDR. A /16 leaves room for /24 public and /20 private subnets per AZ."
  type        = string
  default     = "10.20.0.0/16"
}

variable "azs" {
  description = "Availability zones to spread subnets over (at least two: RDS Multi-AZ and ElastiCache failover need them)."
  type        = list(string)

  validation {
    condition     = length(var.azs) >= 2
    error_message = "Use at least two availability zones."
  }
}

variable "single_nat_gateway" {
  description = "One NAT gateway for all AZs (cheaper, loses egress if that AZ fails). False = one per AZ."
  type        = bool
  default     = false
}

variable "interface_endpoints" {
  description = "AWS services reached through interface VPC endpoints (suffix after com.amazonaws.<region>.)."
  type        = list(string)
  default     = ["secretsmanager", "ecr.api", "ecr.dkr", "logs", "kms", "sts"]
}
