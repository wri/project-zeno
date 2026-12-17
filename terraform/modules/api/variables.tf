variable "aws_region" {
  description = "AWS region"
  type        = string
}

variable "name" {
  description = "Name of the service and its target group"
  type        = string
}

variable "deployment_name" {
  description = "Reported by the API as DEPLOYMENT_NAME"
  type        = string
}

variable "shared_prefix" {
  description = "Name prefix of the shared stack, used to look up its load balancer, cluster and roles"
  type        = string
}

variable "image_repository" {
  description = "Repository holding the API image"
  type        = string
}

variable "image_tag" {
  description = "Commit SHA to run"
  type        = string
}

variable "listener_port" {
  description = "Port on the shared load balancer"
  type        = number
}

variable "subnet_ids" {
  description = "Subnets for the tasks; must be in the shared load balancer's VPC"
  type        = list(string)
}

variable "security_group_ids" {
  description = "Security groups for the tasks"
  type        = list(string)
}

variable "cpu" {
  description = "Fargate CPU units per task"
  type        = number
}

variable "memory" {
  description = "Fargate memory (MiB) per task"
  type        = number
}

variable "desired_count" {
  description = "Task count when not autoscaling"
  type        = number
  default     = 1
}

variable "autoscaling" {
  description = "Scale on average CPU and memory utilization; null runs a fixed desired_count"
  type = object({
    min_capacity  = number
    max_capacity  = number
    cpu_target    = optional(number, 70)
    memory_target = optional(number, 80)
  })
  default = null
}

variable "deployment_minimum_healthy_percent" {
  description = "100 keeps the old tasks serving until new ones are healthy; 0 allows downtime for a faster deploy"
  type        = number
  default     = 0
}

variable "deregistration_delay" {
  description = "Seconds a retiring task gets to finish open requests, including streamed chat responses"
  type        = number
  default     = 5
}

variable "enable_execute_command" {
  description = "Whether ECS Exec is enabled on the tasks"
  type        = bool
  default     = false
}

variable "migrate_on_start" {
  description = "Whether each task migrates the database before serving. Only safe with a single task and its own database."
  type        = bool
  default     = false
}

variable "static_data_bucket" {
  description = "Bucket holding the dataset embeddings index"
  type        = string
}

variable "ssm_prefix" {
  description = "SSM path holding shared secrets, plus <deployment_name>/DATABASE_URL"
  type        = string
}

variable "database_url_parameter_arn" {
  description = "SSM parameter holding DATABASE_URL; defaults to <ssm_prefix>/<deployment_name>/DATABASE_URL"
  type        = string
  default     = null
}

variable "env_config" {
  description = "Non-secret environment variables"
  type        = map(string)
}

variable "secret_env_names" {
  description = "Env vars read from SSM at <ssm_prefix>/<NAME>"
  type        = list(string)
}

variable "tags" {
  description = "Tags for every resource"
  type        = map(string)
}
