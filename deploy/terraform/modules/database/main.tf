# RDS PostgreSQL 16 for one cell (ADR 0069, ADR 0006).
# Multi-AZ, encrypted with the cell CMK, point-in-time recovery for 35 days (the RDS maximum),
# deletion protection on. The master user's password is generated and rotated by RDS in Secrets
# Manager; it is used only once, to create the eximflow_owner / eximflow_app / eximflow_scheduler
# roles (see deploy/README.md "Bootstrap the database roles"). Neither the API nor the workers ever
# see it.
#
# Connection pooling: not created here. Start without a pooler (pool sizes in app settings), then
# choose RDS Proxy or PgBouncer when connection count demands it. Either one runs in transaction
# mode, so set DB_TRANSACTION_POOLER=true on the app (ADR 0006 is compatible: SET LOCAL per
# transaction). See ADR 0069 "Connection pooling".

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

resource "aws_db_subnet_group" "this" {
  name       = var.name
  subnet_ids = var.subnet_ids
}

resource "aws_security_group" "db" {
  name        = "${var.name}-db"
  description = "Postgres from the cell's app tasks only"
  vpc_id      = var.vpc_id

  ingress {
    description     = "Postgres from app tasks"
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = var.allowed_security_group_ids
  }

  tags = { Name = "${var.name}-db" }
}

resource "aws_db_parameter_group" "this" {
  name        = "${var.name}-pg16"
  family      = "postgres16"
  description = "EximFlow Postgres 16 parameters"

  # TLS only. TODO(verify): RDS for PostgreSQL 15+ already defaults this to 1; set explicitly anyway.
  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }

  # Log statements slower than 500 ms (text only; no bind parameters, so no customer values).
  parameter {
    name  = "log_min_duration_statement"
    value = "500"
  }

  parameter {
    name  = "log_lock_waits"
    value = "1"
  }

  # A transaction left open by a crashed worker must not hold row locks (ShipmentCoordinator,
  # ADR 0002) for long.
  parameter {
    name  = "idle_in_transaction_session_timeout"
    value = "60000"
  }

  parameter {
    name  = "track_io_timing"
    value = "1"
  }

  parameter {
    name         = "shared_preload_libraries"
    value        = "pg_stat_statements"
    apply_method = "pending-reboot"
  }

  # Never set log_statement = all / mod: statements carry customer data (BUILD_PROMPT §14).
}

resource "aws_db_instance" "this" {
  identifier     = var.name
  engine         = "postgres"
  engine_version = var.engine_version
  instance_class = var.instance_class

  db_name                       = "eximflow"
  username                      = "eximflow_master"
  manage_master_user_password   = true
  master_user_secret_kms_key_id = var.kms_key_arn

  allocated_storage     = var.allocated_storage_gb
  max_allocated_storage = var.max_allocated_storage_gb
  storage_type          = "gp3"
  storage_encrypted     = true
  kms_key_id            = var.kms_key_arn

  multi_az               = true
  db_subnet_group_name   = aws_db_subnet_group.this.name
  vpc_security_group_ids = [aws_security_group.db.id]
  publicly_accessible    = false
  parameter_group_name   = aws_db_parameter_group.this.name
  ca_cert_identifier     = var.ca_cert_identifier

  # Point-in-time recovery window and daily automated snapshots.
  backup_retention_period   = var.backup_retention_days
  backup_window             = var.backup_window
  maintenance_window        = var.maintenance_window
  copy_tags_to_snapshot     = true
  delete_automated_backups  = false
  deletion_protection       = true
  skip_final_snapshot       = false
  final_snapshot_identifier = "${var.name}-final"

  auto_minor_version_upgrade = true
  apply_immediately          = false

  # TODO(verify): Performance Insights is being folded into CloudWatch Database Insights; check
  # which one to enable when the cell is built.
  performance_insights_enabled          = true
  performance_insights_kms_key_id       = var.kms_key_arn
  performance_insights_retention_period = 7
  enabled_cloudwatch_logs_exports       = ["postgresql", "upgrade"]
}
