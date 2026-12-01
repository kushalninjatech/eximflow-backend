variable "name" {
  description = "Service, task family and role name prefix, e.g. eximflow-in-1-api."
  type        = string
}

variable "cluster_arn" {
  type = string
}

variable "cluster_name" {
  description = "Needed for the autoscaling resource id (service/<cluster>/<service>)."
  type        = string
}

variable "image" {
  description = "Full image reference, e.g. <account>.dkr.ecr.ap-south-1.amazonaws.com/eximflow-backend:v1.2.3."
  type        = string
}

variable "command" {
  description = "Entrypoint role argument(s): [\"api\"], [\"worker\"], [\"beat\"] or [\"migrate\"]."
  type        = list(string)
}

variable "cpu" {
  description = "Fargate task CPU units (256, 512, 1024, 2048, 4096, ...)."
  type        = number
  default     = 512
}

variable "memory" {
  description = "Fargate task memory in MiB (must be a valid pair with cpu)."
  type        = number
  default     = 1024
}

variable "cpu_architecture" {
  description = "X86_64 or ARM64 (Graviton is cheaper; needs an arm64 image, TODO(verify) the build)."
  type        = string
  default     = "X86_64"
}

variable "ephemeral_storage_gib" {
  description = "Task scratch disk, 21-200 GiB; null keeps the 20 GiB default."
  type        = number
  default     = null
}

variable "environment" {
  description = "Plain environment variables (non-secret settings from app/core/config.py)."
  type        = map(string)
  default     = {}
}

variable "secrets" {
  description = "Env var name => Secrets Manager valueFrom (\"<secret arn>:<json key>::\"). Injected at start; never in the task definition in clear."
  type        = map(string)
  default     = {}
}

variable "secret_arns" {
  description = "Secret ARNs the execution role may read (the ones referenced in `secrets`)."
  type        = list(string)
  default     = []
}

variable "kms_key_arn" {
  description = "Cell CMK: secrets and the log group are encrypted with it."
  type        = string
}

variable "task_role_policy_json" {
  description = "IAM policy for the application itself (S3 bucket, KMS data keys, PutMetricData)."
  type        = string
  default     = null
}

variable "create_service" {
  description = "false = task definition only (one-off tasks such as migrate, run with `aws ecs run-task`)."
  type        = bool
  default     = true
}

variable "desired_count" {
  type    = number
  default = 1
}

variable "deployment_minimum_healthy_percent" {
  description = "100 for api/workers (no capacity dip). beat uses 0 with max 100: never two at once."
  type        = number
  default     = 100
}

variable "deployment_maximum_percent" {
  type    = number
  default = 200
}

variable "subnet_ids" {
  type = list(string)
}

variable "security_group_ids" {
  type = list(string)
}

variable "container_port" {
  description = "Container port to expose (api: 8000). null for workers and beat."
  type        = number
  default     = null
}

variable "target_group_arn" {
  description = "ALB target group to register with (api only)."
  type        = string
  default     = null
}

variable "container_health_check" {
  description = "ECS container health check command, e.g. [\"CMD-SHELL\", \"...\"]. null = none."
  type        = list(string)
  default     = null
}

variable "stop_timeout_s" {
  description = "Seconds between SIGTERM and SIGKILL. Fargate allows at most 120."
  type        = number
  default     = 120

  validation {
    condition     = var.stop_timeout_s >= 2 && var.stop_timeout_s <= 120
    error_message = "Fargate stopTimeout must be between 2 and 120 seconds."
  }
}

variable "log_retention_days" {
  type    = number
  default = 30
}

variable "enable_execute_command" {
  description = "ECS Exec for break-glass debugging (also needs ssmmessages permissions on the task role)."
  type        = bool
  default     = false
}

variable "otel_collector_image" {
  description = "ADOT collector sidecar image; null = no sidecar. TODO(verify) the current public.ecr.aws/aws-observability/aws-otel-collector tag."
  type        = string
  default     = null
}

variable "autoscaling" {
  description = "null = fixed desired_count. Set one or more *_target fields to add target-tracking policies."
  type = object({
    min_capacity         = number
    max_capacity         = number
    cpu_target           = optional(number)
    request_count_target = optional(number)
    alb_resource_label   = optional(string)
    queue_backlog_target = optional(number)
    queue_metric = optional(object({
      namespace   = string
      metric_name = string
      dimensions  = map(string)
    }))
  })
  default = null
}
