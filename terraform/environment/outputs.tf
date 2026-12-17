output "api_base_url" {
  description = "Base URL of this environment"
  value       = module.app.api_base_url
}

output "cluster_name" {
  description = "Shared ECS cluster"
  value       = module.app.cluster_name
}

output "service_name" {
  description = "ECS service name"
  value       = module.app.service_name
}

output "task_definition_arn" {
  description = "Task definition revision the service should be running"
  value       = module.app.task_definition_arn
}

# Everything needed to run the migration task. Depends only on resources the
# deploy workflow applies before the service, so it is current at that point.
output "migration" {
  description = "Task definition and network settings for the migration task"
  value = {
    cluster         = var.shared_prefix
    task_definition = aws_ecs_task_definition.migrate.arn
    container       = "migrate"
    subnets         = var.task_subnet_ids
    security_group  = aws_security_group.task.id
  }
}
