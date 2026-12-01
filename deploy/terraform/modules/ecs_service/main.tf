# One EximFlow process type on ECS Fargate (ADR 0069): api, a Celery worker group, beat, or the
# one-off migrate task. Every process runs the same image; the entrypoint role argument
# (docker/entrypoint.sh api|worker|beat|migrate) is the `command`.
#
# Creates: task definition, task + execution IAM roles, a KMS-encrypted log group, and (unless
# create_service = false, used for migrate) an ECS service with optional autoscaling:
#   cpu_target            - ECSServiceAverageCPUUtilization (api)
#   request_count_target  - ALBRequestCountPerTarget (api)
#   queue_backlog_target  - a custom CloudWatch metric, e.g. EximFlow/Celery BacklogPerTask for this
#                           worker group (workers; see ADR 0069 "Autoscaling")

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

data "aws_region" "current" {}
data "aws_partition" "current" {}

locals {
  autoscale = var.create_service && var.autoscaling != null

  health_check = {
    command     = var.container_health_check == null ? [] : var.container_health_check
    interval    = 15
    timeout     = 5
    retries     = 3
    startPeriod = 30
  }

  app_container = merge(
    {
      name                   = "app"
      image                  = var.image
      essential              = true
      command                = var.command
      user                   = "10001" # the image's non-root uid
      readonlyRootFilesystem = false   # TODO: true once the image writes only to a mounted /tmp
      stopTimeout            = var.stop_timeout_s
      environment            = [for key in sort(keys(var.environment)) : { name = key, value = var.environment[key] }]
      secrets                = [for key in sort(keys(var.secrets)) : { name = key, valueFrom = var.secrets[key] }]
      portMappings           = var.container_port == null ? [] : [{ containerPort = var.container_port, protocol = "tcp" }]
      linuxParameters        = { initProcessEnabled = true } # reap zombies, forward SIGTERM
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.this.name
          "awslogs-region"        = data.aws_region.current.name
          "awslogs-stream-prefix" = "app"
        }
      }
    },
    # Only add healthCheck when a command is given.
    { for key, value in { healthCheck = local.health_check } : key => value if var.container_health_check != null },
  )

  # Optional AWS Distro for OpenTelemetry collector sidecar: the app exports OTLP/HTTP to
  # http://127.0.0.1:4318 and the collector forwards to CloudWatch / AMP (ADR 0069 "Observability").
  otel_sidecar = var.otel_collector_image == null ? [] : [
    {
      name      = "otel-collector"
      image     = var.otel_collector_image
      essential = false
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.this.name
          "awslogs-region"        = data.aws_region.current.name
          "awslogs-stream-prefix" = "otel"
        }
      }
    }
  ]
}

resource "aws_cloudwatch_log_group" "this" {
  name              = "/eximflow/${var.name}"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arn
}

# --- IAM ---------------------------------------------------------------------------------------

data "aws_iam_policy_document" "ecs_tasks_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

# Execution role: used by ECS itself to pull the image, write logs and inject secrets.
resource "aws_iam_role" "execution" {
  name               = "${var.name}-exec"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
}

resource "aws_iam_role_policy_attachment" "execution_managed" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:${data.aws_partition.current.partition}:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

data "aws_iam_policy_document" "execution_secrets" {
  statement {
    sid       = "ReadInjectedSecrets"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = var.secret_arns
  }

  statement {
    sid       = "DecryptWithCellKey"
    actions   = ["kms:Decrypt"]
    resources = [var.kms_key_arn]
  }
}

resource "aws_iam_role_policy" "execution_secrets" {
  count = length(var.secret_arns) > 0 ? 1 : 0

  name   = "secrets"
  role   = aws_iam_role.execution.id
  policy = data.aws_iam_policy_document.execution_secrets.json
}

# Task role: what the application code itself may call (S3, KMS envelope encryption, metrics).
resource "aws_iam_role" "task" {
  name               = "${var.name}-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
}

resource "aws_iam_role_policy" "task" {
  count = var.task_role_policy_json == null ? 0 : 1

  name   = "app"
  role   = aws_iam_role.task.id
  policy = var.task_role_policy_json
}

# --- Task definition and service ---------------------------------------------------------------

resource "aws_ecs_task_definition" "this" {
  family                   = var.name
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = tostring(var.cpu)
  memory                   = tostring(var.memory)
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  container_definitions    = jsonencode(concat([local.app_container], local.otel_sidecar))

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = var.cpu_architecture
  }

  # Page rendering and OCR write temporary files; 20 GiB is the Fargate default.
  dynamic "ephemeral_storage" {
    for_each = var.ephemeral_storage_gib == null ? [] : [var.ephemeral_storage_gib]

    content {
      size_in_gib = ephemeral_storage.value
    }
  }
}

resource "aws_ecs_service" "this" {
  count = var.create_service ? 1 : 0

  name             = var.name
  cluster          = var.cluster_arn
  task_definition  = aws_ecs_task_definition.this.arn
  desired_count    = var.desired_count
  launch_type      = "FARGATE"
  platform_version = "LATEST"

  deployment_minimum_healthy_percent = var.deployment_minimum_healthy_percent
  deployment_maximum_percent         = var.deployment_maximum_percent
  health_check_grace_period_seconds  = var.target_group_arn == null ? null : 60
  enable_ecs_managed_tags            = true
  propagate_tags                     = "SERVICE"
  enable_execute_command             = var.enable_execute_command

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = var.subnet_ids
    security_groups  = var.security_group_ids
    assign_public_ip = false
  }

  dynamic "load_balancer" {
    for_each = var.target_group_arn == null ? [] : [var.target_group_arn]

    content {
      target_group_arn = load_balancer.value
      container_name   = "app"
      container_port   = var.container_port
    }
  }

  lifecycle {
    # Autoscaling owns desired_count after the first apply.
    ignore_changes = [desired_count]
  }
}

# --- Autoscaling -------------------------------------------------------------------------------

resource "aws_appautoscaling_target" "this" {
  count = local.autoscale ? 1 : 0

  service_namespace  = "ecs"
  scalable_dimension = "ecs:service:DesiredCount"
  resource_id        = "service/${var.cluster_name}/${aws_ecs_service.this[0].name}"
  min_capacity       = var.autoscaling.min_capacity
  max_capacity       = var.autoscaling.max_capacity
}

resource "aws_appautoscaling_policy" "cpu" {
  count = local.autoscale && try(var.autoscaling.cpu_target, null) != null ? 1 : 0

  name               = "${var.name}-cpu"
  policy_type        = "TargetTrackingScaling"
  service_namespace  = aws_appautoscaling_target.this[0].service_namespace
  scalable_dimension = aws_appautoscaling_target.this[0].scalable_dimension
  resource_id        = aws_appautoscaling_target.this[0].resource_id

  target_tracking_scaling_policy_configuration {
    target_value       = var.autoscaling.cpu_target
    scale_out_cooldown = 60
    scale_in_cooldown  = 300

    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverageCPUUtilization"
    }
  }
}

resource "aws_appautoscaling_policy" "requests" {
  count = local.autoscale && try(var.autoscaling.request_count_target, null) != null ? 1 : 0

  name               = "${var.name}-requests"
  policy_type        = "TargetTrackingScaling"
  service_namespace  = aws_appautoscaling_target.this[0].service_namespace
  scalable_dimension = aws_appautoscaling_target.this[0].scalable_dimension
  resource_id        = aws_appautoscaling_target.this[0].resource_id

  target_tracking_scaling_policy_configuration {
    target_value       = var.autoscaling.request_count_target
    scale_out_cooldown = 60
    scale_in_cooldown  = 300

    predefined_metric_specification {
      predefined_metric_type = "ALBRequestCountPerTarget"
      resource_label         = var.autoscaling.alb_resource_label
    }
  }
}

# Workers: track queue backlog per running task. The metric is published per worker group by the
# queue-depth publisher (ADR 0069); it already divides queue length by running tasks.
resource "aws_appautoscaling_policy" "queue" {
  count = local.autoscale && try(var.autoscaling.queue_backlog_target, null) != null ? 1 : 0

  name               = "${var.name}-queue-backlog"
  policy_type        = "TargetTrackingScaling"
  service_namespace  = aws_appautoscaling_target.this[0].service_namespace
  scalable_dimension = aws_appautoscaling_target.this[0].scalable_dimension
  resource_id        = aws_appautoscaling_target.this[0].resource_id

  # Scale in slowly: a stopped worker has stop_timeout_s to finish its task (acks_late redelivers
  # anything it could not finish).
  target_tracking_scaling_policy_configuration {
    target_value       = var.autoscaling.queue_backlog_target
    scale_out_cooldown = 60
    scale_in_cooldown  = 600

    customized_metric_specification {
      namespace   = var.autoscaling.queue_metric.namespace
      metric_name = var.autoscaling.queue_metric.metric_name
      statistic   = "Average"

      dynamic "dimensions" {
        for_each = var.autoscaling.queue_metric.dimensions

        content {
          name  = dimensions.key
          value = dimensions.value
        }
      }
    }
  }
}
