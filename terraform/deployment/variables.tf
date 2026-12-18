variable "aws_region" {
  description = "AWS region"
  type        = string
  default     = "us-east-1"
}

variable "environment" {
  description = <<-EOT
    Name of a persistent environment, e.g. staging. Leave unset for an ephemeral
    deployment, which is named after its workspace (the commit SHA).
  EOT
  type        = string
  default     = null
}

variable "name_prefix" {
  description = "Prefix of every resource name: <name_prefix>-<name>"
  type        = string
  default     = "horizon-ephemeral"
}

variable "shared_prefix" {
  description = <<-EOT
    Name prefix of the shared stack, used to look up its load balancer, cluster and
    roles.
  EOT
  type        = string
  default     = "horizon-ephemeral"
}

variable "image_tag" {
  description = <<-EOT
    Commit SHA to deploy; must already exist in the image repository.

    No default: a mutable tag would make a deployment unattributable to a revision.
  EOT
  type        = string
}

variable "image_repository" {
  description = "ECR repository holding the API image"
  type        = string
  default     = "public.ecr.aws/b7u8b0a6/project-zeno/zeno"
}

# --- database ----------------------------------------------------------------
# Set seed_snapshot_id (and db_password) for a deployment's own database, or
# db_security_group_id to use an existing one.

variable "seed_snapshot_id" {
  description = <<-EOT
    Snapshot holding the reference data; set to give this deployment its own
    database restored from it. Its schema version is the floor: commits older than
    it cannot run, because migrations only move forward.
  EOT
  type        = string
  default     = null
}

variable "db_password" {
  description = "Master password of the snapshot's database; required with seed_snapshot_id"
  type        = string
  default     = null
  sensitive   = true
}

variable "db_username" {
  description = "Master username for the shared database"
  type        = string
  default     = "postgres"
}

variable "private_subnet_ids" {
  description = "Private subnets for the database"
  type        = list(string)
  default = [
    "subnet-093dc828845e30d17", # us-east-1a
    "subnet-06a71eea1358f008f", # us-east-1b
    "subnet-061f3f293ed2f3f5e", # us-east-1c
  ]
}

variable "db_engine_version" {
  description = "Postgres version"
  type        = string
  default     = "17.9"
}

variable "db_instance_class" {
  description = <<-EOT
    RDS instance class.

    Temporarily db.m6g.large: db.t4g.medium had no capacity in this VPC's availability
    zones. Revert once that clears, or widen the subnet group to more zones.
  EOT
  type        = string
  default     = "db.m6g.large"
}

variable "db_storage_type" {
  description = "RDS storage type"
  type        = string
  default     = "gp3"
}

variable "db_max_allocated_storage" {
  description = "Ceiling for storage autoscaling; billed only as used"
  type        = number
  default     = 300
}

variable "db_security_group_id" {
  description = <<-EOT
    Security group of an existing database, opened to this deployment's tasks. Its
    connection string must already be in SSM at <ssm_prefix>/<name>/DATABASE_URL.
    Required without seed_snapshot_id.
  EOT
  type        = string
  default     = null
}

variable "ssm_prefix" {
  description = "SSM path holding shared secrets, plus <name>/DATABASE_URL"
  type        = string
  default     = "/horizon-ephemeral"
}

# --- service -----------------------------------------------------------------

variable "task_subnet_ids" {
  description = "Subnets for the Fargate tasks; must be in the shared ALB's VPC"
  type        = list(string)
  default = [
    "subnet-0f1544432f2a769d2", # us-east-1a
    "subnet-06be7fcbfc68758ff", # us-east-1b
    "subnet-04591b309ac62bf35", # us-east-1c
  ]
}

variable "listener_port" {
  description = <<-EOT
    Port on the shared load balancer. Leave unset to derive one from the name in
    [listener_port_min, listener_port_max). Persistent environments use a port
    outside that range, which the shared ALB opens only to the VPC's NAT gateway.
  EOT
  type        = number
  default     = null
}

variable "listener_port_min" {
  description = "Low end of the port range ephemeral deployments hash into; must match the shared ALB's public ingress rule"
  type        = number
  default     = 30000
}

variable "listener_port_max" {
  description = "End (exclusive) of the port range ephemeral deployments hash into"
  type        = number
  default     = 31000
}

variable "api_cpu" {
  description = "Fargate CPU units per task"
  type        = number
  default     = 2048
}

variable "api_memory" {
  description = "Fargate memory (MiB) per task"
  type        = number
  default     = 4096
}

variable "desired_count" {
  description = "Task count without autoscaling. Set to 0 to park a deployment without destroying it."
  type        = number
  default     = 1
}

variable "autoscaling" {
  description = "Scale on average CPU and memory utilization between these counts; null runs desired_count"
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
  description = <<-EOT
    Seconds a retiring task gets to finish open requests. Chat responses stream for
    minutes, and whatever is still open after this is cut off.
  EOT
  type        = number
  default     = 5
}

variable "health_check_grace_period" {
  description = <<-EOT
    Seconds a new task may fail health checks before ECS replaces it. Each task
    migrates before it serves, and waits its turn on the migration lock, so this
    must cover the slowest migration plus that wait.
  EOT
  type        = number
  default     = 180
}

variable "enable_execute_command" {
  description = "Whether ECS Exec is enabled on the tasks"
  type        = bool
  default     = false
}

variable "static_data_bucket" {
  description = "Bucket holding the dataset embeddings index"
  type        = string
  default     = "zeno-static-data"
}

variable "env_config" {
  description = "Non-secret environment variables for the API container; the default suits ephemeral deployments"
  type        = map(string)
  default = {
    LOG_FORMAT               = "json"
    LOG_LEVEL                = "info"
    LOG_TO_FILE              = "false"
    GNW_STAGE                = "staging"
    AWS_DEFAULT_REGION       = "us-east-1"
    DATASET_EMBEDDINGS_DB    = "gnw-dataset-index-gemini-v8"
    MODEL                    = "gemini-flash"
    SMALL_MODEL              = "gemini-flash"
    CODING_MODEL             = "gemini-3-flash-preview"
    FALLBACK_MODELS          = "gemini,gemini-flash-lite"
    ALLOW_ANONYMOUS_CHAT     = "false"
    EOAPI_BASE_URL           = "https://eoapi-cache-staging.globalnaturewatch.org"
    LANGFUSE_HOST            = "https://langfuse.staging.globalnaturewatch.org"
    ADMIN_USER_DAILY_QUOTA   = "9999"
    REGULAR_USER_DAILY_QUOTA = "9999"
  }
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
