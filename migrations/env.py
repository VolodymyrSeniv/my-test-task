"""Alembic environment: async engine, all migrations in one transaction under a lock.

Several app instances may start at once; each runs `alembic upgrade head`. The advisory
lock serializes them: the first applies the migrations, the others wait and then find the
schema already at head.
"""

import asyncio

from alembic import context
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from app.settings import Settings

MIGRATION_LOCK_KEY = 72_163_001


def _database_url() -> str:
    """The caller's sqlalchemy.url (the tests set it), otherwise Settings (constitution XIV)."""
    return context.config.get_main_option("sqlalchemy.url") or str(Settings().database_url)


def _run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=None)
    with context.begin_transaction():
        connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": MIGRATION_LOCK_KEY})
        context.run_migrations()


async def _main() -> None:
    engine = create_async_engine(_database_url())
    async with engine.connect() as connection:
        await connection.run_sync(_run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    raise RuntimeError("Offline (SQL script) migrations are not supported.")

asyncio.run(_main())
