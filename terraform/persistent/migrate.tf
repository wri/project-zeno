# One-off task the deploy workflow runs with the new image before the service
# rolls.

resource "aws_cloudwatch_log_group" "jobs" {
  name              = "/aws/ecs/${local.prefix}/jobs"
  retention_in_days = 30

  tags = local.tags
}

resource "aws_ecs_task_definition" "migrate" {
  family                   = "${local.prefix}-migrate"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 512
  memory                   = 1024
  execution_role_arn       = module.app.task_execution_role_arn
  task_role_arn            = module.app.task_role_arn

  container_definitions = jsonencode([{
    name      = "migrate"
    image     = "${var.image_repository}:${var.image_tag}"
    essential = true

    # With migrations off, the task only fails if the image expects a schema
    # the database does not have, so a deploy can never change the schema.
    command = var.migrations_enabled ? ["/app/db/migrate.sh"] : [
      "/bin/sh", "-c", "cd /app/db && exec uv run --no-sync alembic current --check-heads",
    ]

    environment = module.app.environment
    secrets     = module.app.secrets

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.jobs.name
        awslogs-region        = var.aws_region
        awslogs-stream-prefix = "migrate"
      }
    }
  }])

  tags = local.tags
}
