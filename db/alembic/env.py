import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = None

# Any fixed number; every process migrating this database uses the same one.
MIGRATION_LOCK_ID = 727_001


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = os.environ["DATABASE_URL"]
    # Convert async postgresql URLs to sync for alembic migrations
    if "+asyncpg://" in url:
        url = url.replace("+asyncpg://", "+psycopg2://")

    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """

    url = os.environ["DATABASE_URL"]
    # Convert async postgresql URLs to sync for alembic migrations
    if "+asyncpg://" in url:
        url = url.replace("+asyncpg://", "+psycopg2://")

    # No pool: closing the connection below must end the database session,
    # which is what releases the lock. A pooled connection would stay open and
    # keep holding it, so a second Alembic command in the same process (as the
    # migration tests run) would wait forever.
    connectable = create_engine(url, poolclass=NullPool)

    with connectable.connect() as connection:
        # Every API task migrates as it starts, and a deploy starts several at
        # once. They take turns on this lock: the first migrates, the rest wait
        # and then find the database already at head. Postgres releases it when
        # the session ends, including when a task dies mid-migration.
        connection.execute(
            text("SELECT pg_advisory_lock(:id)"), {"id": MIGRATION_LOCK_ID}
        )
        # End the transaction the SELECT opened, so Alembic begins and commits
        # its own. The session-level lock outlives it.
        connection.commit()

        context.configure(
            connection=connection,
            target_metadata=target_metadata,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
