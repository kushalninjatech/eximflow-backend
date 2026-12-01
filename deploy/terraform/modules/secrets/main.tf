# Secrets and keys for one cell (ADR 0069):
# - one customer-managed KMS key (CMK) per cell. It encrypts RDS, ElastiCache, S3, Secrets Manager,
#   CloudWatch Logs and ECR at rest, and it is the key-encryption key (KEK) for field-level envelope
#   encryption of bank details (ADR 0067): the app asks KMS for a data key, never holds the CMK.
# - Secrets Manager secrets as empty shells. Values are written either by the cell composition
#   (infrastructure-derived values such as DSNs) or by a person out of band (vendor API keys).
#   No secret value is ever committed to this repository or put in a tfvars file.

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

data "aws_caller_identity" "current" {}
data "aws_region" "current" {}
data "aws_partition" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  region     = data.aws_region.current.name
  partition  = data.aws_partition.current.partition
}

data "aws_iam_policy_document" "kms" {
  # The account administers the key; services and roles get access through IAM policies.
  statement {
    sid       = "AccountAdministration"
    actions   = ["kms:*"]
    resources = ["*"]

    principals {
      type        = "AWS"
      identifiers = ["arn:${local.partition}:iam::${local.account_id}:root"]
    }
  }

  # CloudWatch Logs needs an explicit key-policy grant to encrypt log groups with a CMK.
  statement {
    sid = "CloudWatchLogs"
    actions = [
      "kms:Encrypt*",
      "kms:Decrypt*",
      "kms:ReEncrypt*",
      "kms:GenerateDataKey*",
      "kms:Describe*",
    ]
    resources = ["*"]

    principals {
      type        = "Service"
      identifiers = ["logs.${local.region}.amazonaws.com"]
    }

    condition {
      test     = "ArnLike"
      variable = "kms:EncryptionContext:aws:logs:arn"
      values   = ["arn:${local.partition}:logs:${local.region}:${local.account_id}:log-group:*"]
    }
  }
}

resource "aws_kms_key" "cell" {
  description             = "EximFlow ${var.name}: data at rest and KEK for field-level envelope encryption (ADR 0067)"
  enable_key_rotation     = true
  deletion_window_in_days = 30
  policy                  = data.aws_iam_policy_document.kms.json
}

resource "aws_kms_alias" "cell" {
  name          = "alias/${var.name}"
  target_key_id = aws_kms_key.cell.key_id
}

resource "aws_secretsmanager_secret" "this" {
  for_each = var.secrets

  name                    = "${var.name}/${each.key}"
  description             = each.value
  kms_key_id              = aws_kms_key.cell.arn
  recovery_window_in_days = var.recovery_window_in_days
}
