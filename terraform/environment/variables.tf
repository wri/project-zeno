variable "aws_region" {
  description = "AWS region"
  type        = string
  default     = "us-east-1"
}

variable "environment" {
  description = "Environment name, e.g. staging; names every resource and the SSM path of its DATABASE_URL"
  type        = string
}

variable "shared_prefix" {
  description = "Name prefix of the shared stack, used to look up its load balancer, cluster and roles"
  type        = string
  default     = "horizon-ephemeral"
}

variable "image_tag" {
  description = "Commit SHA to deploy; must already exist in the image repository"
  type        = string
}

variable "image_repository" {
  description = "Repository holding the API image"
  type        = string
  default     = "public.ecr.aws/b7u8b0a6/project-zeno/zeno"
}

variable "listener_port" {
  description = <<-EOT
    Port on the shared load balancer. Must be inside the shared ALB's ingress range
    and outside the range ephemeral environments hash into.
  EOT
  type        = number
}

variable "task_subnet_ids" {
  description = "Subnets for the Fargate tasks; must be in the shared ALB's VPC"
  type        = list(string)
}

variable "db_security_group_id" {
  description = "Security group on the database instance that this environment's tasks are allowed through"
  type        = string
}

variable "ssm_prefix" {
  description = "SSM path holding shared secrets, plus <environment>/DATABASE_URL"
  type        = string
  default     = "/horizon-ephemeral"
}

variable "static_data_bucket" {
  description = "Bucket holding the dataset embeddings index"
  type        = string
  default     = "zeno-static-data"
}

variable "api_cpu" {
  description = "Fargate CPU units for the API task"
  type        = number
}

variable "api_memory" {
  description = "Fargate memory (MiB) for the API task"
  type        = number
}

variable "autoscaling" {
  description = "API task count range, and the average utilization percentages to scale on"
  type = object({
    min_capacity  = number
    max_capacity  = number
    cpu_target    = optional(number, 70)
    memory_target = optional(number, 80)
  })
}

variable "deregistration_delay" {
  description = <<-EOT
    Seconds a retiring task gets to finish open requests. Chat responses stream for
    minutes, and whatever is still open after this is cut off.
  EOT
  type        = number
  default     = 300
}

variable "migrations_enabled" {
  description = <<-EOT
    Whether deploys migrate the database. When off, a deploy fails instead if the
    image has migrations the database lacks; use while another deployment shares
    the database.
  EOT
  type        = bool
  default     = true
}

variable "env_config" {
  description = "Non-secret environment variables for the API and the migration task"
  type        = map(string)
}

variable "secret_env_names" {
  description = "Env vars read from SSM at <ssm_prefix>/<NAME>, written out of band"
  type        = list(string)
  default = [
    "GOOGLE_API_KEY",
    "ANTHROPIC_API_KEY",
    "WRI_BEARER_TOKEN",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
    "OPENROUTER_API_KEY",
    "MAPBOX_API_TOKEN",
  ]
}
