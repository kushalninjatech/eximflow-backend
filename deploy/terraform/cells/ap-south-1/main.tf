# Cell in-1 (AWS ap-south-1, Mumbai): the first EximFlow regional cell (ADR 0003, ADR 0069).
# A cell is one full stack: VPC, RDS Postgres, ElastiCache Redis, Qdrant, S3, ALB and the ECS
# services below. Tenants whose home cell is in-1 live here and nowhere else.
#
#   api            2+ tasks behind the ALB, scales on CPU and requests per target
#   worker-general queues default,ingest,integrations   scales on queue backlog
#   worker-ai-fast queue  ai_fast                       scales on queue backlog
#   worker-ai-heavy queue ai_heavy                      scales on queue backlog, separately sized
#   beat           exactly 1 task (RedBeat), never 2 during a deploy
#   migrate        task definition only; run once per release before rolling the services
#
# SKELETON: reviewed for intent, not yet planned or applied against an account. ADR 0069 is
# "proposed"; do not apply before the owner approves it (it creates paid infrastructure).

terraform {
  required_version = ">= 1.6"
  required_providers {
    # TODO(verify): bump to the current major (v6 exists) and re-run validate before first apply.
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

# Credentials come from the environment (SSO profile or the CI OIDC role), never from this file.
provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project     = "eximflow"
      Cell        = var.cell_id
      Environment = var.environment
      ManagedBy   = "terraform"
    }
  }
}

data "aws_caller_identity" "current" {}

locals {
  name  = "eximflow-${var.cell_id}"
  image = "${aws_ecr_repository.backend.repository_url}:${var.image_tag}"

  # Plain settings shared by every process (names from app/core/config.py).
  common_env = {
    APP_ENV                  = "production"
    CELL_ID                  = var.cell_id
    REGION                   = var.region
    LOG_LEVEL                = "INFO"
    STORAGE_PROVIDER         = "s3"
    S3_REGION                = var.region
    S3_BUCKET                = module.storage.bucket_name
    S3_ENDPOINT_URL          = "https://s3.${var.region}.amazonaws.com"
    VECTOR_PROVIDER          = "qdrant"
    QDRANT_URL               = module.qdrant.url
    AUTH_PROVIDER            = "clerk"
    AUTH_ISSUER              = var.auth_issuer
    AUTH_JWKS_URL            = var.auth_jwks_url
    CORS_ORIGINS             = jsonencode(var.cors_origins)
    AI_ALLOWED_REGIONS       = jsonencode(var.ai_allowed_regions)
    MESSAGING_PROVIDER       = "composio"
    LLM_TRACING              = var.llm_tracing
    LANGFUSE_BASE_URL        = var.langfuse_base_url
    LANGFUSE_CAPTURE_CONTENT = "false" # prompts and responses hold customer data
    OTEL_SERVICE_NAME        = "eximflow"
    # The ADOT sidecar listens on localhost; empty disables export (app/core/tracing.py).
    OTEL_EXPORTER_OTLP_ENDPOINT = var.otel_collector_image == null ? "" : "http://127.0.0.1:4318"
    # KEK for field-level envelope encryption (ADR 0067). TODO(verify) the setting name ADR 0067 uses.
    FIELD_ENCRYPTION_KMS_KEY_ID = module.secrets.kms_alias_name
  }

  # Secrets injected as env vars by ECS ("<secret arn>:<json key>::"). api and workers never get
  # POSTGRES_MIGRATE_DSN; only the migrate task does.
  runtime_secrets = merge(
    {
      POSTGRES_DSN      = "${module.secrets.secret_arns["db-app"]}:POSTGRES_DSN::"
      REDIS_URL         = "${module.secrets.secret_arns["redis"]}:REDIS_URL::"
      CELERY_BROKER_URL = "${module.secrets.secret_arns["redis"]}:CELERY_BROKER_URL::"
    },
    # Vendor keys, typed in by a person after the first apply. ECS refuses to start a task whose
    # referenced JSON key is missing, so this list must match what is stored.
    { for key in var.vendor_secret_keys : key => "${module.secrets.secret_arns["app-runtime"]}:${key}::" },
  )

  runtime_secret_arns = [
    module.secrets.secret_arns["db-app"],
    module.secrets.secret_arns["redis"],
    module.secrets.secret_arns["app-runtime"],
  ]

  worker_groups = {
    general = {
      queues = "default,ingest,integrations"
      cpu    = 1024
      memory = 2048
      min    = 1
      max    = 6
      target = 20 # queued tasks per running worker task
    }
    ai-fast = {
      queues = "ai_fast"
      cpu    = 1024
      memory = 2048
      min    = 1
      max    = 8
      target = 10
    }
    ai-heavy = {
      queues = "ai_heavy"
      cpu    = 2048
      memory = 4096
      min    = var.ai_heavy_min_tasks
      max    = 4
      target = 2 # long, expensive runs: add a task early
    }
  }
}

# --- Keys and secrets --------------------------------------------------------------------------

module "secrets" {
  source = "../../modules/secrets"

  name = local.name
  secrets = {
    "db-app"      = "eximflow_app credentials and POSTGRES_DSN (written by Terraform)"
    "db-owner"    = "eximflow_owner credentials and POSTGRES_MIGRATE_DSN (written by Terraform; migrate task only)"
    "redis"       = "Redis AUTH token, REDIS_URL and CELERY_BROKER_URL (written by Terraform)"
    "app-runtime" = "Vendor API keys and webhook secrets (written by a person, JSON keys = env var names)"
  }
}

# Generated here so the DSNs can be assembled; they live in the (encrypted, access-controlled)
# Terraform state and in Secrets Manager. Alphanumeric only, so they are URL-safe in DSNs.
resource "random_password" "db_app" {
  length  = 40
  special = false
}

resource "random_password" "db_owner" {
  length  = 40
  special = false
}

resource "random_password" "redis_auth" {
  length  = 64
  special = false
}

# TODO(verify): asyncpg accepts ssl=require via SQLAlchemy's URL; switch to verify-full with the
# RDS CA bundle baked into the image.
resource "aws_secretsmanager_secret_version" "db_app" {
  secret_id = module.secrets.secret_arns["db-app"]
  secret_string = jsonencode({
    username     = "eximflow_app"
    password     = random_password.db_app.result
    POSTGRES_DSN = "postgresql+asyncpg://eximflow_app:${random_password.db_app.result}@${module.database.address}:${module.database.port}/eximflow?ssl=require"
  })
}

resource "aws_secretsmanager_secret_version" "db_owner" {
  secret_id = module.secrets.secret_arns["db-owner"]
  secret_string = jsonencode({
    username             = "eximflow_owner"
    password             = random_password.db_owner.result
    POSTGRES_MIGRATE_DSN = "postgresql+asyncpg://eximflow_owner:${random_password.db_owner.result}@${module.database.address}:${module.database.port}/eximflow?ssl=require"
  })
}

# TODO(verify): the ssl_cert_reqs query parameter as accepted by both redis-py and Celery's broker.
resource "aws_secretsmanager_secret_version" "redis" {
  secret_id = module.secrets.secret_arns["redis"]
  secret_string = jsonencode({
    auth_token        = random_password.redis_auth.result
    REDIS_URL         = "rediss://:${random_password.redis_auth.result}@${module.cache.primary_endpoint_address}:${module.cache.port}/0?ssl_cert_reqs=required"
    CELERY_BROKER_URL = "rediss://:${random_password.redis_auth.result}@${module.cache.primary_endpoint_address}:${module.cache.port}/1?ssl_cert_reqs=required"
  })
}

# --- Network and data stores -------------------------------------------------------------------

module "network" {
  source = "../../modules/network"

  name               = local.name
  vpc_cidr           = var.vpc_cidr
  azs                = var.azs
  single_nat_gateway = var.single_nat_gateway
}

# One security group for every app task (api, workers, beat, migrate). Data stores admit it.
resource "aws_security_group" "app" {
  name        = "${local.name}-app"
  description = "EximFlow app tasks"
  vpc_id      = module.network.vpc_id

  ingress {
    description     = "API from the load balancer"
    from_port       = 8000
    to_port         = 8000
    protocol        = "tcp"
    security_groups = [module.alb.security_group_id]
  }

  egress {
    description = "Data stores, VPC endpoints and the internet via NAT (LLM providers, Composio, Clerk)"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = { Name = "${local.name}-app" }
}

module "database" {
  source = "../../modules/database"

  name                       = local.name
  vpc_id                     = module.network.vpc_id
  subnet_ids                 = module.network.private_subnet_ids
  allowed_security_group_ids = [aws_security_group.app.id]
  kms_key_arn                = module.secrets.kms_key_arn
  instance_class             = var.db_instance_class
  allocated_storage_gb       = var.db_allocated_storage_gb
}

module "cache" {
  source = "../../modules/cache"

  name                       = local.name
  vpc_id                     = module.network.vpc_id
  subnet_ids                 = module.network.private_subnet_ids
  allowed_security_group_ids = [aws_security_group.app.id]
  kms_key_arn                = module.secrets.kms_key_arn
  auth_token                 = random_password.redis_auth.result
  node_type                  = var.redis_node_type
}

module "storage" {
  source = "../../modules/storage"

  bucket_name          = "${local.name}-documents-${data.aws_caller_identity.current.account_id}"
  kms_key_arn          = module.secrets.kms_key_arn
  cors_allowed_origins = var.cors_origins
}

module "qdrant" {
  source = "../../modules/qdrant"

  name                       = local.name
  mode                       = var.qdrant_mode
  managed_url                = var.qdrant_managed_url
  vpc_id                     = module.network.vpc_id
  subnet_ids                 = module.network.private_subnet_ids
  allowed_security_group_ids = [aws_security_group.app.id]
  kms_key_arn                = module.secrets.kms_key_arn
}

module "alb" {
  source = "../../modules/alb"

  name              = local.name
  vpc_id            = module.network.vpc_id
  vpc_cidr          = module.network.vpc_cidr
  public_subnet_ids = module.network.public_subnet_ids
  certificate_arn   = var.certificate_arn
  waf_web_acl_arn   = var.waf_web_acl_arn
}

# --- Image registry and cluster ----------------------------------------------------------------

# The release workflow pushes here (.github/workflows/release.yml). When a second cell exists, move
# this to a shared stack and use ECR cross-region replication so every cell pulls in-region.
resource "aws_ecr_repository" "backend" {
  name                 = "eximflow-backend"
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "KMS"
    kms_key         = module.secrets.kms_key_arn
  }
}

resource "aws_ecs_cluster" "this" {
  name = local.name

  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

# What the application code may do: read/write its bucket, use the cell CMK for envelope
# encryption (ADR 0067), publish metrics through the ADOT sidecar.
data "aws_iam_policy_document" "app_task" {
  statement {
    sid       = "DocumentsBucket"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket", "s3:AbortMultipartUpload"]
    resources = [module.storage.bucket_arn, "${module.storage.bucket_arn}/*"]
  }

  statement {
    sid       = "CellKey"
    actions   = ["kms:Encrypt", "kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    resources = [module.secrets.kms_key_arn]
  }

  statement {
    sid       = "Metrics"
    actions   = ["cloudwatch:PutMetricData"]
    resources = ["*"]

    condition {
      test     = "StringLike"
      variable = "cloudwatch:namespace"
      values   = ["EximFlow/*", "ECS/*"]
    }
  }
}

# --- Services ----------------------------------------------------------------------------------

module "api" {
  source = "../../modules/ecs_service"

  name                  = "${local.name}-api"
  cluster_arn           = aws_ecs_cluster.this.arn
  cluster_name          = aws_ecs_cluster.this.name
  image                 = local.image
  command               = ["api"]
  cpu                   = 1024
  memory                = 2048
  desired_count         = var.api_desired_count
  environment           = local.common_env
  secrets               = local.runtime_secrets
  secret_arns           = local.runtime_secret_arns
  kms_key_arn           = module.secrets.kms_key_arn
  task_role_policy_json = data.aws_iam_policy_document.app_task.json
  subnet_ids            = module.network.private_subnet_ids
  security_group_ids    = [aws_security_group.app.id]
  container_port        = 8000
  target_group_arn      = module.alb.target_group_arn
  otel_collector_image  = var.otel_collector_image
  # The image is Python; no curl needed.
  container_health_check = ["CMD-SHELL", "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/healthz', timeout=3)\""]

  autoscaling = {
    min_capacity         = var.api_desired_count
    max_capacity         = var.api_max_tasks
    cpu_target           = 60
    request_count_target = 300 # TODO(verify) after the M12 load test
    alb_resource_label   = module.alb.request_count_resource_label
  }
}

module "worker" {
  source   = "../../modules/ecs_service"
  for_each = local.worker_groups

  name                  = "${local.name}-worker-${each.key}"
  cluster_arn           = aws_ecs_cluster.this.arn
  cluster_name          = aws_ecs_cluster.this.name
  image                 = local.image
  command               = ["worker"]
  cpu                   = each.value.cpu
  memory                = each.value.memory
  desired_count         = each.value.min
  environment           = merge(local.common_env, { CELERY_QUEUES = each.value.queues })
  secrets               = local.runtime_secrets
  secret_arns           = local.runtime_secret_arns
  kms_key_arn           = module.secrets.kms_key_arn
  task_role_policy_json = data.aws_iam_policy_document.app_task.json
  subnet_ids            = module.network.private_subnet_ids
  security_group_ids    = [aws_security_group.app.id]
  ephemeral_storage_gib = each.key == "general" ? 40 : null # page rendering and OCR scratch
  otel_collector_image  = var.otel_collector_image

  autoscaling = {
    min_capacity         = each.value.min
    max_capacity         = each.value.max
    queue_backlog_target = each.value.target
    queue_metric = {
      namespace   = "EximFlow/Celery"
      metric_name = "BacklogPerTask"
      dimensions  = { Cell = var.cell_id, QueueGroup = each.key }
    }
  }
}

# Exactly one beat. Deploys stop the old task before starting the new one (min 0 / max 100); the
# RedBeat lock in Redis is the second guard against two schedulers.
module "beat" {
  source = "../../modules/ecs_service"

  name                               = "${local.name}-beat"
  cluster_arn                        = aws_ecs_cluster.this.arn
  cluster_name                       = aws_ecs_cluster.this.name
  image                              = local.image
  command                            = ["beat"]
  cpu                                = 256
  memory                             = 512
  desired_count                      = 1
  deployment_minimum_healthy_percent = 0
  deployment_maximum_percent         = 100
  environment                        = local.common_env
  secrets                            = local.runtime_secrets
  secret_arns                        = local.runtime_secret_arns
  kms_key_arn                        = module.secrets.kms_key_arn
  task_role_policy_json              = data.aws_iam_policy_document.app_task.json
  subnet_ids                         = module.network.private_subnet_ids
  security_group_ids                 = [aws_security_group.app.id]
}

# One-off: `aws ecs run-task` with this task definition runs `alembic upgrade head` as
# eximflow_owner (POSTGRES_MIGRATE_DSN). It gets only the owner DSN, nothing else.
module "migrate" {
  source = "../../modules/ecs_service"

  name               = "${local.name}-migrate"
  cluster_arn        = aws_ecs_cluster.this.arn
  cluster_name       = aws_ecs_cluster.this.name
  image              = local.image
  command            = ["migrate"]
  cpu                = 512
  memory             = 1024
  create_service     = false
  environment        = { APP_ENV = "production", CELL_ID = var.cell_id, REGION = var.region }
  secrets            = { POSTGRES_MIGRATE_DSN = "${module.secrets.secret_arns["db-owner"]}:POSTGRES_MIGRATE_DSN::" }
  secret_arns        = [module.secrets.secret_arns["db-owner"]]
  kms_key_arn        = module.secrets.kms_key_arn
  subnet_ids         = module.network.private_subnet_ids
  security_group_ids = [aws_security_group.app.id]
}

# --- Outputs (used by the deploy runbook and CI) -----------------------------------------------

output "api_dns_name" {
  value = module.alb.dns_name
}

output "ecr_repository_url" {
  value = aws_ecr_repository.backend.repository_url
}

output "ecs_cluster_name" {
  value = aws_ecs_cluster.this.name
}

output "migrate_task_definition_family" {
  value = module.migrate.task_definition_family
}

output "private_subnet_ids" {
  value = module.network.private_subnet_ids
}

output "app_security_group_id" {
  value = aws_security_group.app.id
}

output "nat_public_ips" {
  value = module.network.nat_public_ips
}

output "service_names" {
  value = merge(
    { api = module.api.service_name, beat = module.beat.service_name },
    { for key, worker in module.worker : "worker-${key}" => worker.service_name },
  )
}
