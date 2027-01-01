output "api_base_url" {
  description = "Base URL of this deployment"
  value       = local.api_base_url
}

output "listener_port" {
  description = "Port this deployment listens on"
  value       = local.listener_port
}

output "db_instance_identifier" {
  description = "This deployment's own database instance; null when it uses an existing one"
  value       = try(aws_db_instance.main[0].identifier, null)
}

output "cluster_name" {
  description = "Shared ECS cluster"
  value       = data.aws_ecs_cluster.shared.cluster_name
}

output "service_name" {
  description = "ECS service name"
  value       = module.service.name
}

output "task_definition_arn" {
  description = "Task definition revision the service should be running"
  value       = module.service.task_definition_arn
}
