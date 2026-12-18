# The API as an ECS service behind its own port on the shared load balancer.
# Used by both the ephemeral and the persistent environments, so they run the
# same container the same way; what differs between them is a variable.

terraform {
  required_version = ">= 1.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~>6"
    }
  }
}

data "aws_caller_identity" "current" {}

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

locals {
  api_base_url = "http://${data.aws_lb.shared.dns_name}:${var.listener_port}"

  embeddings_db = var.env_config["DATASET_EMBEDDINGS_DB"]

  # Where the volume shared with data-sync is mounted. Not /app/data: the image
  # ships the blog corpus and its index there, and a mount would hide them.
  sync_dir = "/mnt/data-sync"

  start_command = join(" && ", concat(
    ["mkdir -p /app/data", "cp ${local.sync_dir}/${local.embeddings_db} /app/data/"],
    var.migrate_on_start ? ["/app/db/migrate.sh"] : [],
    # Keep idle connections open longer than the load balancer does (300s), or
    # it can reuse one uvicorn has just closed and return a 502.
    ["exec uv run --no-sync uvicorn src.api.app:app --host 0.0.0.0 --port 8000 --timeout-keep-alive 310"],
  ))

  secret_arn_prefix = "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter${var.ssm_prefix}"

  environment = [
    for name, value in merge(
      var.env_config,
      {
        API_BASE_URL    = local.api_base_url
        DEPLOYMENT_NAME = var.deployment_name
      },
    ) : { name = name, value = value }
  ]

  secrets = concat(
    [{ name = "DATABASE_URL", valueFrom = coalesce(var.database_url_parameter_arn, "${local.secret_arn_prefix}/${var.deployment_name}/DATABASE_URL") }],
    [for name in var.secret_env_names : {
      name      = name
      valueFrom = "${local.secret_arn_prefix}/${name}"
    }],
  )
}

resource "aws_lb_target_group" "api" {
  name        = substr(var.name, 0, 32)
  port        = 8000
  protocol    = "HTTP"
  target_type = "ip" # required for Fargate
  vpc_id      = data.aws_lb.shared.vpc_id

  deregistration_delay              = var.deregistration_delay
  load_balancing_cross_zone_enabled = true

  health_check {
    enabled             = true
    path                = "/openapi.json"
    port                = "traffic-port"
    protocol            = "HTTP"
    matcher             = "200"
    interval            = 30
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 5
  }

  tags = var.tags

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_lb_listener" "api" {
  load_balancer_arn = data.aws_lb.shared.arn
  port              = var.listener_port
  protocol          = "HTTP"

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api.arn
  }

  tags = var.tags
}

module "service" {
  source  = "terraform-aws-modules/ecs/aws//modules/service"
  version = "6.3.0"

  name        = var.name
  cluster_arn = data.aws_ecs_cluster.shared.arn

  cpu    = var.cpu
  memory = var.memory

  create_task_exec_iam_role = false
  task_exec_iam_role_arn    = data.aws_iam_role.task_execution.arn
  create_tasks_iam_role     = false
  tasks_iam_role_arn        = data.aws_iam_role.task.arn

  # Only the initial count when autoscaling, which owns it afterwards.
  desired_count            = var.autoscaling == null ? var.desired_count : var.autoscaling.min_capacity
  enable_autoscaling       = var.autoscaling != null
  autoscaling_min_capacity = try(var.autoscaling.min_capacity, 1)
  autoscaling_max_capacity = try(var.autoscaling.max_capacity, 1)
  autoscaling_policies = {
    cpu = {
      policy_type = "TargetTrackingScaling"
      target_tracking_scaling_policy_configuration = {
        predefined_metric_specification = {
          predefined_metric_type = "ECSServiceAverageCPUUtilization"
        }
        target_value = try(var.autoscaling.cpu_target, 70)
      }
    }
    memory = {
      policy_type = "TargetTrackingScaling"
      target_tracking_scaling_policy_configuration = {
        predefined_metric_specification = {
          predefined_metric_type = "ECSServiceAverageMemoryUtilization"
        }
        target_value = try(var.autoscaling.memory_target, 80)
      }
    }
  }

  assign_public_ip                   = true
  enable_execute_command             = var.enable_execute_command
  health_check_grace_period_seconds  = 180
  deployment_minimum_healthy_percent = var.deployment_minimum_healthy_percent
  deployment_maximum_percent         = 200

  deployment_circuit_breaker = {
    enable   = true
    rollback = true
  }

  container_definitions = {
    # Fetches the dataset embeddings index, which the image does not carry.
    # Runs to completion before the api container starts.
    data-sync = {
      image     = "amazon/aws-cli:2.44.3"
      essential = false

      command = [
        "s3", "cp",
        "s3://${var.static_data_bucket}/${local.embeddings_db}",
        "${local.sync_dir}/${local.embeddings_db}",
      ]

      mountPoints = [{
        sourceVolume  = "data"
        containerPath = local.sync_dir
        readOnly      = false
      }]

      enable_cloudwatch_logging = true
    }

    api = {
      image     = "${var.image_repository}:${var.image_tag}"
      essential = true

      # The image declares no entrypoint.
      command = ["/bin/sh", "-c", local.start_command]

      portMappings = [{
        name          = "api"
        containerPort = 8000
        hostPort      = 8000
        protocol      = "tcp"
      }]

      dependsOn = [{
        containerName = "data-sync"
        condition     = "SUCCESS"
      }]

      mountPoints = [{
        sourceVolume  = "data"
        containerPath = local.sync_dir
        readOnly      = true
      }]

      environment = local.environment
      secrets     = local.secrets

      readonlyRootFilesystem    = false
      enable_cloudwatch_logging = true
    }
  }

  volume = {
    data = {}
  }

  load_balancer = {
    api = {
      target_group_arn = aws_lb_target_group.api.arn
      container_name   = "api"
      container_port   = 8000
    }
  }

  subnet_ids            = var.subnet_ids
  security_group_ids    = var.security_group_ids
  create_security_group = false

  depends_on = [aws_lb_listener.api]

  tags = var.tags
}
