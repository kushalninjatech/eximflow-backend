# Qdrant for one cell (ADR 0069, ADR 0005). Two modes:
#
#   managed     - Qdrant Cloud cluster in the same AWS region, created in the Qdrant Cloud console
#                 (or its own Terraform provider, TODO(verify)). Nothing is created here; the URL is
#                 passed through and the API key lives in the app-runtime secret (QDRANT_API_KEY).
#   self_hosted - one EC2 instance running the Qdrant container with an encrypted gp3 EBS volume.
#
# Why not ECS Fargate + EFS: Qdrant requires block storage with a POSIX file system and lists NFS
# (which EFS is) as unsupported. Fargate's attachable EBS volumes live and die with one task, so a
# replaced task would start empty. A single EC2 host (or an ECS service on an EC2 capacity provider)
# with its own EBS volume is the smallest correct self-hosted shape.
#
# Qdrant is never the source of truth (ADR 0005): every vector can be rebuilt from Postgres by
# re-embedding, so a lost node costs rebuild time and embedding spend, not data.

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

locals {
  self_hosted = var.mode == "self_hosted"
}

resource "aws_security_group" "qdrant" {
  count = local.self_hosted ? 1 : 0

  name        = "${var.name}-qdrant"
  description = "Qdrant HTTP and gRPC from the cell's app tasks only"
  vpc_id      = var.vpc_id

  ingress {
    description     = "Qdrant REST and gRPC"
    from_port       = 6333
    to_port         = 6334
    protocol        = "tcp"
    security_groups = var.allowed_security_group_ids
  }

  egress {
    description = "Image pulls and snapshot uploads"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = { Name = "${var.name}-qdrant" }
}

data "aws_ssm_parameter" "al2023_arm64" {
  count = local.self_hosted ? 1 : 0

  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64"
}

data "aws_iam_policy_document" "ec2_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

# No SSH: operators reach the host through SSM Session Manager.
resource "aws_iam_role" "qdrant" {
  count = local.self_hosted ? 1 : 0

  name               = "${var.name}-qdrant"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume.json
}

resource "aws_iam_role_policy_attachment" "ssm" {
  count = local.self_hosted ? 1 : 0

  role       = aws_iam_role.qdrant[0].name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_instance_profile" "qdrant" {
  count = local.self_hosted ? 1 : 0

  name = "${var.name}-qdrant"
  role = aws_iam_role.qdrant[0].name
}

resource "aws_instance" "qdrant" {
  count = local.self_hosted ? 1 : 0

  ami                    = data.aws_ssm_parameter.al2023_arm64[0].insecure_value
  instance_type          = var.instance_type
  subnet_id              = var.subnet_ids[0]
  vpc_security_group_ids = [aws_security_group.qdrant[0].id]
  iam_instance_profile   = aws_iam_instance_profile.qdrant[0].name

  metadata_options {
    http_tokens = "required" # IMDSv2 only
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = 20
    encrypted   = true
    kms_key_id  = var.kms_key_arn
  }

  # TODO(verify): mount the data volume at /var/lib/qdrant (device name differs on Nitro), install
  # Docker, run qdrant/qdrant:<pinned tag> with QDRANT__SERVICE__API_KEY from Secrets Manager and
  # TLS, and configure snapshots to the cell bucket. Kept as a placeholder until self-hosting is
  # chosen.
  user_data = <<-EOT
    #!/bin/bash
    echo "qdrant bootstrap placeholder: image ${var.qdrant_image}" > /etc/motd
  EOT

  tags = { Name = "${var.name}-qdrant" }

  lifecycle {
    ignore_changes = [ami] # AMI updates are a planned replacement, not a drift
  }
}

resource "aws_ebs_volume" "data" {
  count = local.self_hosted ? 1 : 0

  availability_zone = aws_instance.qdrant[0].availability_zone
  size              = var.data_volume_size_gb
  type              = "gp3"
  encrypted         = true
  kms_key_id        = var.kms_key_arn

  tags = { Name = "${var.name}-qdrant-data" }
}

resource "aws_volume_attachment" "data" {
  count = local.self_hosted ? 1 : 0

  device_name = "/dev/sdf"
  volume_id   = aws_ebs_volume.data[0].id
  instance_id = aws_instance.qdrant[0].id
}
