environment = "staging"

# Above the 30000-30999 range ephemeral environments hash into; still inside
# the shared ALB's ingress rule.
listener_port = 31000

task_subnet_ids = [
  "subnet-0f1544432f2a769d2", # us-east-1a
  "subnet-06be7fcbfc68758ff", # us-east-1b
  "subnet-04591b309ac62bf35", # us-east-1c
]

# EKS cluster security group on zeno-db-staging.
db_security_group_id = "sg-0faa61711b77d9e14"

# EKS staging shares the database and runs its own migrations; turn on once
# it no longer serves the API.
migrations_enabled = false

api_cpu    = 1024
api_memory = 4096

autoscaling = {
  min_capacity = 2
  max_capacity = 5
}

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
