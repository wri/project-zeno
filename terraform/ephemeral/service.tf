# This deployment's API service, on its own port of the shared load balancer.

module "app" {
  source = "../modules/api"

  aws_region      = var.aws_region
  name            = local.prefix
  deployment_name = local.env_name
  shared_prefix   = var.shared_prefix

  image_repository = var.image_repository
  image_tag        = var.image_tag
  listener_port    = local.listener_port

  cpu           = var.api_cpu
  memory        = var.api_memory
  desired_count = var.desired_count

  # One task with its own database, so it can migrate as it starts.
  migrate_on_start = true

  subnet_ids         = var.public_subnet_ids
  security_group_ids = [data.aws_security_group.task.id]

  static_data_bucket = var.static_data_bucket
  ssm_prefix         = var.ssm_prefix
  env_config         = var.env_config
  secret_env_names   = var.secret_env_names

  database_url_parameter_arn = aws_ssm_parameter.database_url.arn

  tags = local.tags
}

# The service was defined directly in this stack before the module existed.
# These let deployments created back then be updated in place.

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
