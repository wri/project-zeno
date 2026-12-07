# One-off tasks that run the API image with a different command: migrations,
# run by the deploy workflow before the service rolls, and the daily Langfuse
# trace ingest, run on a schedule.

resource "aws_cloudwatch_log_group" "jobs" {
  name              = "/aws/ecs/${local.prefix}/jobs"
  retention_in_days = 30

  tags = local.tags
}

locals {
  jobs = {
    # With migrations off, the task only fails if the image expects a schema
    # the database does not have, so a deploy can never change the schema.
    migrate = {
      command = var.migrations_enabled ? ["/app/db/migrate.sh"] : [
        "/bin/sh", "-c", "cd /app/db && exec uv run --no-sync alembic current --check-heads",
      ]
    }
    langfuse-ingest = {
      command = ["uv", "run", "--no-sync", "python", "src/api/cli.py", "ingest-langfuse-traces"]
    }
  }

  job_containers = {
    for name, job in local.jobs : name => jsonencode([{
      name        = name
      image       = "${var.image_repository}:${var.image_tag}"
      essential   = true
      command     = job.command
      environment = local.container_environment
      secrets     = local.container_secrets

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.jobs.name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = name
        }
      }
    }])
  }
}

resource "aws_ecs_task_definition" "migrate" {
  family                   = "${local.prefix}-migrate"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.job_cpu
  memory                   = var.job_memory
  execution_role_arn       = data.aws_iam_role.task_execution.arn
  task_role_arn            = data.aws_iam_role.task.arn
  container_definitions    = local.job_containers["migrate"]

  tags = local.tags
}

resource "aws_ecs_task_definition" "langfuse_ingest" {
  family                   = "${local.prefix}-langfuse-ingest"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.job_cpu
  memory                   = var.job_memory
  execution_role_arn       = data.aws_iam_role.task_execution.arn
  task_role_arn            = data.aws_iam_role.task.arn
  container_definitions    = local.job_containers["langfuse-ingest"]

  tags = local.tags
}

# --- schedule --------------------------------------------------------------

data "aws_iam_policy_document" "scheduler_assume" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  name               = "${local.prefix}-scheduler"
  assume_role_policy = data.aws_iam_policy_document.scheduler_assume.json
  tags               = local.tags
}

data "aws_iam_policy_document" "scheduler_run_task" {
  statement {
    effect    = "Allow"
    actions   = ["ecs:RunTask"]
    resources = ["arn:aws:ecs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:task-definition/${aws_ecs_task_definition.langfuse_ingest.family}:*"]

    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values   = [data.aws_ecs_cluster.shared.arn]
    }
  }

  statement {
    effect    = "Allow"
    actions   = ["iam:PassRole"]
    resources = [data.aws_iam_role.task_execution.arn, data.aws_iam_role.task.arn]
  }
}

resource "aws_iam_role_policy" "scheduler_run_task" {
  name   = "run-task"
  role   = aws_iam_role.scheduler.id
  policy = data.aws_iam_policy_document.scheduler_run_task.json
}

# EventBridge does not prevent overlapping runs; a daily schedule for a job
# that takes well under a day makes that moot.
resource "aws_scheduler_schedule" "langfuse_ingest" {
  name                = "${local.prefix}-langfuse-ingest"
  schedule_expression = var.langfuse_ingest_schedule
  state               = var.langfuse_ingest_enabled ? "ENABLED" : "DISABLED"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = data.aws_ecs_cluster.shared.arn
    role_arn = aws_iam_role.scheduler.arn

    ecs_parameters {
      task_definition_arn = aws_ecs_task_definition.langfuse_ingest.arn
      launch_type         = "FARGATE"

      network_configuration {
        subnets          = var.task_subnet_ids
        security_groups  = [aws_security_group.task.id]
        assign_public_ip = true
      }
    }

    retry_policy {
      maximum_retry_attempts = 2
    }
  }
}
