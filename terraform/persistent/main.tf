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

locals {
  prefix = "horizon-${var.environment}"

  tags = {
    Project     = "Horizon"
    Component   = "persistent-env"
    Environment = var.environment
    Commit      = var.image_tag
    ManagedBy   = "terraform"
  }
}

data "aws_lb" "shared" {
  name = var.shared_prefix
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
