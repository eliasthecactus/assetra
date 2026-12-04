"""Alembic environment. ``assetra.core.migrate`` passes an open connection in ``config.attributes``."""

from __future__ import annotations

from alembic import context

from assetra.core import models  # noqa: F401  (registers core tables on Base.metadata)
from assetra.core.db import Base

config = context.config
connection = config.attributes.get("connection")
if connection is None:
    raise RuntimeError("run migrations through assetra.core.migrate (or `assetra migrate`)")

context.configure(
    connection=connection,
    target_metadata=Base.metadata,
    render_as_batch=connection.dialect.name == "sqlite",
    compare_type=True,
)
with context.begin_transaction():
    context.run_migrations()
