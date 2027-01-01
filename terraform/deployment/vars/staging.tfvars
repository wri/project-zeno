environment = "staging"
name_prefix = "horizon"

# Outside the 30000-30999 range ephemeral deployments hash into; the shared ALB
# opens it only to the VPC's NAT gateway, so it is reached through EKS ingress.
listener_port = 31000

# The existing zeno-db-staging, through the EKS cluster security group on it.
db_security_group_id = "sg-0faa61711b77d9e14"

api_cpu    = 1024
api_memory = 4096

autoscaling = {
  min_capacity = 2
  max_capacity = 5
}

# Keep serving while a deploy rolls, and give streamed chats time to finish.
deployment_minimum_healthy_percent = 100
deregistration_delay               = 300
enable_execute_command             = true

# Several tasks start together, and each migrates in turn before serving.
health_check_grace_period = 900

env_config = {
  LOG_FORMAT                   = "json"
  LOG_LEVEL                    = "info"
  LOG_TO_FILE                  = "false"
  GNW_STAGE                    = "staging"
  AWS_DEFAULT_REGION           = "us-east-1"
  DATASET_EMBEDDINGS_DB        = "gnw-dataset-index-gemini-v14"
  MODEL                        = "gemini-flash"
  SMALL_MODEL                  = "gemini-flash"
  CODING_MODEL                 = "gemini-3-flash-preview"
  FALLBACK_MODELS              = "gemini,gemini-flash-lite"
  CODING_FALLBACK_MODELS       = "gemini-3.1-pro-preview,gemini-2.5-pro"
  ALLOW_ANONYMOUS_CHAT         = "false"
  EOAPI_BASE_URL               = "https://eoapi-cache-staging.globalnaturewatch.org"
  LANGFUSE_HOST                = "https://langfuse.staging.globalnaturewatch.org"
  ADMIN_USER_DAILY_QUOTA       = "9999"
  REGULAR_USER_DAILY_QUOTA     = "20"
  PRO_USER_DAILY_QUOTA         = "100"
  CUSTOM_AOI_ANALYTICS_ENABLED = "true"

  # Both connection pools (SQLAlchemy and the agent checkpointer) take these,
  # so each task opens up to 2 x (5 + 10) = 30. At 5 tasks, doubled during a
  # rolling deploy, that is 300 at most, against zeno-db-staging's limit of
  # about 400. EKS staging shares that limit and still allows 100 overflow, so
  # lower it there too before load testing both at once.
  DB_POOL_SIZE    = "5"
  DB_MAX_OVERFLOW = "10"
}
