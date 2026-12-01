variable "name" {
  description = "Load balancer name (at most 28 characters, the target group appends -api)."
  type        = string
}

variable "vpc_id" {
  type = string
}

variable "vpc_cidr" {
  type = string
}

variable "public_subnet_ids" {
  type = list(string)
}

variable "certificate_arn" {
  description = "ACM certificate for the API hostname (e.g. api.in-1.eximflow.online), in the cell's region."
  type        = string
}

variable "ssl_policy" {
  description = "TODO(verify) the newest recommended TLS 1.3 policy name when the cell is built."
  type        = string
  default     = "ELBSecurityPolicy-TLS13-1-2-2021-06"
}

variable "target_port" {
  description = "Port uvicorn listens on in the api container."
  type        = number
  default     = 8000
}

variable "idle_timeout_s" {
  description = "Must outlive one SSE connection (SSE_MAX_CONNECTION_S = 300) plus margin."
  type        = number
  default     = 330

  validation {
    condition     = var.idle_timeout_s >= 330
    error_message = "The idle timeout must be >= 330 so the ALB never cuts an SSE stream (SSE_MAX_CONNECTION_S = 300)."
  }
}

variable "waf_web_acl_arn" {
  description = "Optional WAFv2 web ACL (REGIONAL scope) to attach. null = no WAF."
  type        = string
  default     = null
}

variable "access_logs_bucket" {
  description = "Optional S3 bucket for ALB access logs (needs the ELB log-delivery bucket policy)."
  type        = string
  default     = null
}
