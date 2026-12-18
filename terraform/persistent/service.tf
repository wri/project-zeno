module "app" {
  source = "../modules/api"

  aws_region      = var.aws_region
  name            = local.prefix
  deployment_name = var.environment
  shared_prefix   = var.shared_prefix

  image_repository = var.image_repository
  image_tag        = var.image_tag
  listener_port    = var.listener_port

  cpu         = var.api_cpu
  memory      = var.api_memory
  autoscaling = var.autoscaling

  deployment_minimum_healthy_percent = 100
  deregistration_delay               = var.deregistration_delay
  enable_execute_command             = true

  # Migrations run as a separate task before each deploy (migrate.tf), so
  # several tasks starting at once never race on them.
  migrate_on_start = false

  subnet_ids         = var.task_subnet_ids
  security_group_ids = [aws_security_group.task.id]

  static_data_bucket = var.static_data_bucket
  ssm_prefix         = var.ssm_prefix
  env_config         = var.env_config
  secret_env_names   = var.secret_env_names

  tags = local.tags
}

# The service was defined directly in this stack before the module existed.
# These keep the running one instead of recreating it.

moved {
  from = module.api
  to   = module.app.module.service
}

moved {
  from = aws_lb_target_group.api
  to   = module.app.aws_lb_target_group.api
}

moved {
  from = aws_lb_listener.api
  to   = module.app.aws_lb_listener.api
}
