# Either this deployment's own database, restored from the reference snapshot
# (ephemeral, when seed_snapshot_id is set), or access to an existing one
# (persistent, through db_security_group_id).
#
# Restoring is fast because RDS hydrates the volume from S3 lazily, so the
# instance is usable in a few minutes; early queries are slower until blocks
# fault in. Cloning a database on a shared instance was tried instead and took
# far longer, because that copy is eager and throttled by the instance's own IO.

locals {
  own_database = var.seed_snapshot_id != null

  database_url_parameter = "${var.ssm_prefix}/${local.name}/DATABASE_URL"
}

# --- own database ----------------------------------------------------------

data "aws_security_group" "bastion" {
  count = local.own_database ? 1 : 0

  filter {
    name   = "tag:Name"
    values = ["${var.shared_prefix}-bastion"]
  }
}

resource "aws_db_subnet_group" "main" {
  count = local.own_database ? 1 : 0

  name       = local.prefix
  subnet_ids = var.private_subnet_ids

  tags = merge(local.tags, { Name = local.prefix })
}

resource "aws_security_group" "db" {
  count = local.own_database ? 1 : 0

  name_prefix = "${local.prefix}-db-"
  vpc_id      = data.aws_lb.shared.vpc_id
  description = "Database for deployment ${local.name}"

  ingress {
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.task.id]
    description     = "Allow this deployment tasks to reach Postgres"
  }

  ingress {
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [data.aws_security_group.bastion[0].id]
    description     = "Allow the bastion to reach Postgres for ad-hoc psql"
  }

  tags = merge(local.tags, { Name = "${local.prefix}-db" })

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_db_instance" "main" {
  count = local.own_database ? 1 : 0

  identifier          = "${local.prefix}-db"
  snapshot_identifier = var.seed_snapshot_id

  engine                = "postgres"
  engine_version        = var.db_engine_version
  instance_class        = var.db_instance_class
  max_allocated_storage = var.db_max_allocated_storage
  storage_type          = var.db_storage_type

  # Inherited from the snapshot; setting it would force replacement.
  password = var.db_password

  db_subnet_group_name   = aws_db_subnet_group.main[0].name
  vpc_security_group_ids = [aws_security_group.db[0].id]
  publicly_accessible    = false

  # Disposable: the snapshot is the only copy worth keeping.
  backup_retention_period = 0
  skip_final_snapshot     = true
  apply_immediately       = true

  tags = merge(local.tags, { Name = "${local.prefix}-db" })

  lifecycle {
    precondition {
      condition     = var.db_password != null
      error_message = "db_password is required with seed_snapshot_id."
    }
  }
}

resource "aws_ssm_parameter" "database_url" {
  count = local.own_database ? 1 : 0

  name        = local.database_url_parameter
  description = "Connection string for deployment ${local.name}"
  type        = "SecureString"
  value = format(
    "postgresql+asyncpg://%s:%s@%s/postgres",
    var.db_username,
    var.db_password,
    aws_db_instance.main[0].address,
  )

  tags = local.tags
}

# --- existing database -----------------------------------------------------

# The database is not managed here; this only opens it to this deployment's
# tasks. Its connection string is written to the SSM parameter out of band.
resource "aws_vpc_security_group_ingress_rule" "database" {
  count = local.own_database ? 0 : 1

  security_group_id            = var.db_security_group_id
  referenced_security_group_id = aws_security_group.task.id
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
  description                  = "Postgres from ${local.prefix} tasks"

  tags = local.tags

  lifecycle {
    precondition {
      condition     = var.db_security_group_id != null
      error_message = "Set seed_snapshot_id for a database of this deployment's own, or db_security_group_id to use an existing one."
    }
  }
}
