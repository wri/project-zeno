output "api_base_url" {
  description = "Base URL for this deployment"
  value       = module.app.api_base_url
}

output "listener_port" {
  description = "Port this environment listens on, derived from the workspace name"
  value       = local.listener_port
}

output "db_instance_identifier" {
  description = "This deployment's database instance"
  value       = aws_db_instance.main.identifier
}

output "service_name" {
  description = "ECS service name"
  value       = module.app.service_name
}

output "cluster_name" {
  description = "Shared ECS cluster"
  value       = module.app.cluster_name
}
