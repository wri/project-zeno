# The API service, behind its own port on the shared load balancer.

locals {
  embeddings_db = var.env_config["DATASET_EMBEDDINGS_DB"]

  # Where the volume shared with data-sync is mounted. Not /app/data: the image
  # ships the blog corpus and its index there, and a mount would hide them.
  sync_dir = "/mnt/data-sync"

  # Every task migrates before serving. Tasks that start together take turns
  # on a Postgres advisory lock (db/alembic/env.py), so only the first one
  # changes the schema; the rest find it already at head.
  start_command = join(" && ", [
    "mkdir -p /app/data",
    "cp ${local.sync_dir}/${local.embeddings_db} /app/data/",
    "/app/db/migrate.sh",
    # Keep idle connections open longer than the load balancer does (300s), or
    # it can reuse one uvicorn has just closed and return a 502.
    "exec uv run --no-sync uvicorn src.api.app:app --host 0.0.0.0 --port 8000 --timeout-keep-alive 310",
  ])

  secret_arn_prefix = "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter${var.ssm_prefix}"

  container_environment = [
    for name, value in merge(
      var.env_config,
      {
        API_BASE_URL    = local.api_base_url
        DEPLOYMENT_NAME = local.name
      },
    ) : { name = name, value = value }
  ]

  container_secrets = concat(
    # An ephemeral deployment's own parameter by reference, so the tasks wait
    # for it to exist.
    [{ name = "DATABASE_URL", valueFrom = try(aws_ssm_parameter.database_url[0].arn, "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter${local.database_url_parameter}") }],
    [for name in var.secret_env_names : {
      name      = name
      valueFrom = "${local.secret_arn_prefix}/${name}"
    }],
  )
}

resource "aws_lb_target_group" "api" {
  name        = substr(local.prefix, 0, 32)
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

  tags = local.tags

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_lb_listener" "api" {
  load_balancer_arn = data.aws_lb.shared.arn
  port              = local.listener_port
  protocol          = "HTTP"

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api.arn
  }

  tags = local.tags
}

module "service" {
  source  = "terraform-aws-modules/ecs/aws//modules/service"
  version = "6.3.0"

  name        = local.prefix
  cluster_arn = data.aws_ecs_cluster.shared.arn

  cpu    = var.api_cpu
  memory = var.api_memory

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
  health_check_grace_period_seconds  = var.health_check_grace_period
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

      environment = local.container_environment
      secrets     = local.container_secrets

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

  subnet_ids            = var.task_subnet_ids
  security_group_ids    = [aws_security_group.task.id]
  create_security_group = false

  depends_on = [aws_lb_listener.api]

  tags = local.tags
}

# Earlier layouts kept the service elsewhere: ephemeral deployments at
# module.api, staging at module.app.module.service. These keep running
# deployments rather than recreating them; Terraform follows the chain.

moved {
  from = module.api
  to   = module.app.module.service
}

moved {
  from = module.app.module.service
  to   = module.service
}

moved {
  from = module.app.aws_lb_target_group.api
  to   = aws_lb_target_group.api
}

moved {
  from = module.app.aws_lb_listener.api
  to   = aws_lb_listener.api
}

moved {
  from = aws_vpc_security_group_ingress_rule.database
  to   = aws_vpc_security_group_ingress_rule.database[0]
}
