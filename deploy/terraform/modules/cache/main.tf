# ElastiCache Redis 7 for one cell (ADR 0069).
# Cluster mode disabled, so logical databases work exactly as locally:
#   db 0 = REDIS_URL         cache, locks, rate limits, AI budgets, SSE fan-out (ADR 0028), RedBeat
#   db 1 = CELERY_BROKER_URL Celery broker
# The Celery broker must never lose a key, so the whole node runs `maxmemory-policy noeviction`:
# when memory is full, writes fail loudly instead of silently dropping queued tasks. That means
# every cache/rate-limit key in db 0 must carry a TTL, and memory is alarmed on (ADR 0069). If the
# cache ever needs LRU eviction, split it onto its own replication group with allkeys-lru.

terraform {
  required_version = ">= 1.6"
  required_providers {
    # TODO(verify): bump to the current major (v6 exists) and re-run validate before first apply.
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

resource "aws_elasticache_subnet_group" "this" {
  name       = var.name
  subnet_ids = var.subnet_ids
}

resource "aws_security_group" "redis" {
  name        = "${var.name}-redis"
  description = "Redis from the cell's app tasks only"
  vpc_id      = var.vpc_id

  ingress {
    description     = "Redis (TLS) from app tasks"
    from_port       = 6379
    to_port         = 6379
    protocol        = "tcp"
    security_groups = var.allowed_security_group_ids
  }

  tags = { Name = "${var.name}-redis" }
}

resource "aws_elasticache_parameter_group" "this" {
  name        = "${var.name}-redis7"
  family      = "redis7"
  description = "EximFlow: Celery broker safe (no eviction)"

  parameter {
    name  = "maxmemory-policy"
    value = "noeviction"
  }
}

resource "aws_elasticache_replication_group" "this" {
  replication_group_id = var.name
  description          = "EximFlow ${var.name}: cache (db 0) and Celery broker (db 1)"

  engine               = "redis"
  engine_version       = var.engine_version
  node_type            = var.node_type
  port                 = 6379
  parameter_group_name = aws_elasticache_parameter_group.this.name
  subnet_group_name    = aws_elasticache_subnet_group.this.name
  security_group_ids   = [aws_security_group.redis.id]

  # One primary + one replica in another AZ, automatic failover.
  num_cache_clusters         = var.num_cache_clusters
  automatic_failover_enabled = var.num_cache_clusters > 1
  multi_az_enabled           = var.num_cache_clusters > 1

  at_rest_encryption_enabled = true
  kms_key_id                 = var.kms_key_arn
  transit_encryption_enabled = true # clients use rediss://
  auth_token                 = var.auth_token

  snapshot_retention_limit   = var.snapshot_retention_days
  snapshot_window            = var.snapshot_window
  maintenance_window         = var.maintenance_window
  auto_minor_version_upgrade = true
  apply_immediately          = false
}
