# One API deployment on the shared load balancer and cluster: its service,
# listener, security group and, for ephemeral deployments, its own database.
#
# The same configuration serves both kinds; the variables decide which:
#   ephemeral   one workspace per commit (named after it), own database
#               restored from a snapshot, a single task
#   persistent  e.g. staging: vars/<name>.tfvars sets `environment`, an
#               existing database, autoscaling and longer draining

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
  persistent = var.environment != null

  # Ephemeral deployments are named after their workspace, the commit SHA.
  name   = coalesce(var.environment, terraform.workspace)
  prefix = "${var.name_prefix}-${local.name}"

  # Ephemeral deployments are separated by port, derived from the name so it is
  # stable across applies; a collision means renaming one.
  listener_port = coalesce(
    var.listener_port,
    var.listener_port_min + parseint(substr(sha256(local.name), 0, 4), 16) % (var.listener_port_max - var.listener_port_min),
  )

  api_base_url = "http://${data.aws_lb.shared.dns_name}:${local.listener_port}"

  tags = {
    Project     = "Horizon"
    Component   = local.persistent ? "persistent-env" : "ephemeral-env"
    Environment = local.name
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

# One per deployment, so only this deployment's tasks can reach its database.
resource "aws_security_group" "task" {
  name_prefix = "${local.prefix}-task-"
  vpc_id      = data.aws_lb.shared.vpc_id
  # Kept from when staging also ran one-off jobs: changing a security group's
  # description replaces the group.
  description = "API service and one-off jobs for ${local.name}"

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
