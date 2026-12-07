output "api_base_url" {
  description = "Base URL of this environment"
  value       = local.api_base_url
}

output "cluster_name" {
  description = "Shared ECS cluster"
  value       = data.aws_ecs_cluster.shared.cluster_name
}

output "service_name" {
  description = "ECS service name"
  value       = module.api.name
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
