variable "region" {
  description = "AWS region of this cell."
  type        = string
  default     = "ap-south-1"
}

variable "cell_id" {
  description = "CELL_ID on every log line, trace and metric (ADR 0003). Lowercase, short."
  type        = string
  default     = "in-1"
}

variable "environment" {
  description = "production or staging (a staging cell is a full, smaller copy)."
  type        = string
  default     = "production"
}

variable "image_tag" {
  description = "Release tag pushed by .github/workflows/release.yml, e.g. v1.4.0. Never `latest`."
  type        = string

  validation {
    condition     = var.image_tag != "latest"
    error_message = "Deploy an immutable release tag, not latest."
  }
}

# --- Network ---

variable "vpc_cidr" {
  type    = string
  default = "10.20.0.0/16"
}

variable "azs" {
  type    = list(string)
  default = ["ap-south-1a", "ap-south-1b", "ap-south-1c"]
}

variable "single_nat_gateway" {
  description = "true saves two NAT gateways in a small first cell at the cost of AZ-resilient egress."
  type        = bool
  default     = true
}

# --- Edge ---

variable "certificate_arn" {
  description = "ACM certificate (ap-south-1) for the API hostname."
  type        = string
}

variable "waf_web_acl_arn" {
  description = "Optional WAFv2 web ACL ARN; null = none."
  type        = string
  default     = null
}

variable "cors_origins" {
  description = "Web app origins (CORS_ORIGINS and S3 CORS)."
  type        = list(string)
  default     = ["https://app.eximflow.online"]
}

variable "ai_allowed_regions" {
  description = <<-EOT
    AI_ALLOWED_REGIONS (ADR 0013 amendment 1): where this cell lets AI providers process data,
    matched against each model's `allowed_regions` in tasks.yaml. No default: every cell decides.
    ["global"] admits today's providers (global endpoints); ["in"] admits none until an in-region
    model entry exists, so AI degrades to the manual path.
  EOT
  type        = list(string)

  validation {
    condition     = length(var.ai_allowed_regions) > 0 && alltrue([for r in var.ai_allowed_regions : can(regex("^[a-z][a-z0-9-]{1,31}$", r))])
    error_message = "List at least one region such as \"in\", \"eu\" or \"global\"."
  }
}

# --- Data stores ---

variable "db_instance_class" {
  type    = string
  default = "db.t4g.medium"
}

variable "db_allocated_storage_gb" {
  type    = number
  default = 50
}

variable "redis_node_type" {
  type    = string
  default = "cache.t4g.small"
}

variable "qdrant_mode" {
  description = "managed (Qdrant Cloud in-region, recommended) or self_hosted."
  type        = string
  default     = "managed"
}

variable "qdrant_managed_url" {
  description = "Qdrant Cloud cluster URL when qdrant_mode = managed."
  type        = string
  default     = null
}

# --- App settings that differ per cell ---

variable "auth_issuer" {
  description = "AUTH_ISSUER: the Clerk Frontend API URL of the production instance."
  type        = string
}

variable "auth_jwks_url" {
  description = "AUTH_JWKS_URL: <issuer>/.well-known/jwks.json."
  type        = string
}

variable "llm_tracing" {
  description = "LLM_TRACING: none until the self-hosted Langfuse of ADR 0070 is approved and running."
  type        = string
  default     = "none"
}

variable "langfuse_base_url" {
  description = "LANGFUSE_BASE_URL of the cell's Langfuse (ADR 0070); empty when tracing is off."
  type        = string
  default     = ""
}

variable "otel_collector_image" {
  description = "ADOT collector sidecar image; null = no sidecar and no OTLP export. TODO(verify) the tag."
  type        = string
  default     = null
}

variable "vendor_secret_keys" {
  description = "JSON keys of the app-runtime secret injected as env vars. Must all exist in the secret, or tasks will not start."
  type        = list(string)
  default = [
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GOOGLE_API_KEY",
    "JEV_API_KEY",
    "COMPOSIO_API_KEY",
    "COMPOSIO_WEBHOOK_SECRET",
    "AUTH_WEBHOOK_SECRET",
    "TERMINAL49_API_KEY",
    "TERMINAL49_WEBHOOK_SECRET",
    "QDRANT_API_KEY",
  ]
}

# --- Capacity ---

variable "api_desired_count" {
  description = "API tasks at rest (and the autoscaling minimum). 2 = one per AZ for availability."
  type        = number
  default     = 2
}

variable "api_max_tasks" {
  type    = number
  default = 10
}

variable "ai_heavy_min_tasks" {
  description = "0 lets ai_heavy scale to zero when idle (first job then waits for a task to start)."
  type        = number
  default     = 1
}
