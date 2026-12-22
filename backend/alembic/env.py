from logging.config import fileConfig
import os
import sys
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, inspect, pool, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_database_url
from app.db.models import SCHEMA_LOCK_ID, Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

config.set_main_option("sqlalchemy.url", get_database_url().replace("%", "%%"))
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            if connection.dialect.name == "postgresql":
                connection.execute(text(f"SELECT pg_advisory_xact_lock({SCHEMA_LOCK_ID})"))
            # The two experimental branches both forked from 0002. Their
            # additive tables/columns remain intact; 0003-5 inspect before DDL.
            if inspect(connection).has_table("alembic_version"):
                connection.execute(text(
                    "UPDATE alembic_version SET version_num='0002_telegram_delivery_logs' "
                    "WHERE version_num IN ('0003_dynamic_instruments', '0003_agent_supervisor_and_option_legs')"
                ))
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
