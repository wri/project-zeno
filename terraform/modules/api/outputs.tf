output "api_base_url" {
  description = "Base URL of this deployment"
  value       = local.api_base_url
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

# For one-off tasks that run the same image with the same configuration.

output "environment" {
  description = "Container environment variables"
  value       = local.environment
}

output "secrets" {
  description = "Container secret references"
  value       = local.secrets
}

output "task_execution_role_arn" {
  description = "Shared task execution role"
  value       = data.aws_iam_role.task_execution.arn
}

output "task_role_arn" {
  description = "Shared task role"
  value       = data.aws_iam_role.task.arn
}
