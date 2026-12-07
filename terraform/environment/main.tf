terraform {
  required_version = ">= 1.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~>6"
    }
  }
}

terraform {
  backend "s3" {
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = var.aws_region
}

data "aws_caller_identity" "current" {}

locals {
  prefix = "horizon-${var.environment}"

  api_base_url = "http://${data.aws_lb.shared.dns_name}:${var.listener_port}"

  secret_arn_prefix = "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter${var.ssm_prefix}"

  # Shared by the API service and the one-off jobs, so both see the same config.
  container_environment = [
    for name, value in merge(
      var.env_config,
      {
        API_BASE_URL    = local.api_base_url
        DEPLOYMENT_NAME = var.environment
      },
    ) : { name = name, value = value }
  ]

  container_secrets = concat(
    [{ name = "DATABASE_URL", valueFrom = "${local.secret_arn_prefix}/${var.environment}/DATABASE_URL" }],
    [for name in var.secret_env_names : {
      name      = name
      valueFrom = "${local.secret_arn_prefix}/${name}"
    }],
  )

  tags = {
    Project     = "Horizon"
    Component   = "persistent-env"
    Environment = var.environment
    Commit      = var.image_tag
    ManagedBy   = "terraform"
  }
}

# --- shared infrastructure, looked up by name ------------------------------

data "aws_lb" "shared" {
  name = var.shared_prefix
}

data "aws_ecs_cluster" "shared" {
  cluster_name = var.shared_prefix
}

data "aws_iam_role" "task_execution" {
  name = "${var.shared_prefix}-task-execution"
}

data "aws_iam_role" "task" {
  name = "${var.shared_prefix}-task"
}

# --- network access --------------------------------------------------------

resource "aws_security_group" "task" {
  name_prefix = "${local.prefix}-task-"
  vpc_id      = data.aws_lb.shared.vpc_id
  description = "API service and one-off jobs for ${var.environment}"

  ingress {
    from_port       = 8000
    to_port         = 8000
    protocol        = "tcp"
    security_groups = data.aws_lb.shared.security_groups
    description     = "Allow the load balancer to reach the API"
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
    description = "Allow all outbound traffic"
  }

  tags = merge(local.tags, { Name = "${local.prefix}-task" })

  lifecycle {
    create_before_destroy = true
  }
}

# The database is not managed here; this only opens it to this environment's tasks.
resource "aws_vpc_security_group_ingress_rule" "database" {
  security_group_id            = var.db_security_group_id
  referenced_security_group_id = aws_security_group.task.id
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
  description                  = "Postgres from ${local.prefix} tasks"

  tags = local.tags
}
