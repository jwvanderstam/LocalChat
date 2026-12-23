"""Alembic environment: connects as the schema's owner, with the settings the app uses."""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine

from src.db.connection import owner_connection_kwargs

# Only the alembic command line has cmd_opts, and only it needs alembic.ini's logging. In
# process, at startup, fileConfig would replace the application's own logging for good.
if context.config.cmd_opts is not None and context.config.config_file_name is not None:
    fileConfig(context.config.config_file_name)

if context.is_offline_mode():
    context.configure(dialect_name="postgresql", literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine("postgresql+psycopg://", connect_args=owner_connection_kwargs())
    with engine.connect() as connection:
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()
