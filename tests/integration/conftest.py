"""Integration test infrastructure: a real PostgreSQL from TEST_DATABASE_URL.

Without TEST_DATABASE_URL the tests fail instead of being skipped: a silently skipped
concurrency suite would prove nothing (constitution X).
"""

import asyncio
import os
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.main import create_app

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"

# Larger than the biggest asyncio.gather fan-out in the tests (50 requests, SC-001), so that
# concurrent requests really hit the database at the same time instead of queueing for a
# connection.
TEST_POOL_SIZE = 60

INVARIANT_VIOLATIONS = text(
    """
    SELECT u.id, u.balance, COALESCE(SUM(l.amount), 0) AS ledger_sum
    FROM users u
    LEFT JOIN ledger l ON l.user_id = u.id
    GROUP BY u.id, u.balance
    HAVING u.balance <> COALESCE(SUM(l.amount), 0)
    """
)


async def _recreate_schema(url: str) -> None:
    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    await engine.dispose()


@pytest.fixture(scope="session")
def database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.fail(
            "TEST_DATABASE_URL is not set. Integration tests need a real PostgreSQL: "
            "`docker compose --profile test up -d db-test` and "
            "TEST_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5433/credits_test",
            pytrace=False,
        )
    database = make_url(url).database or ""
    if not database.endswith("_test"):
        pytest.fail(
            f"Refusing to use database {database!r} from TEST_DATABASE_URL: integration tests "
            "drop and recreate its schema, so its name must end with '_test'.",
            pytrace=False,
        )
    return url


@pytest.fixture(scope="session")
def migrated_database(database_url: str) -> str:
    """Fresh schema built by the real migrations, once per test session.

    Sync on purpose: migrations/env.py runs its own event loop.
    """
    asyncio.run(_recreate_schema(database_url))
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")
    return database_url


@pytest.fixture(scope="session")
async def engine(migrated_database: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(migrated_database)
    yield engine
    await engine.dispose()


@pytest.fixture(autouse=True)
async def clean_database(engine: AsyncEngine) -> AsyncIterator[None]:
    """Empty tables before each test; after it, check balance = SUM(ledger.amount)."""
    async with engine.begin() as conn:
        await conn.execute(
            text("TRUNCATE users, payments, generations, ledger RESTART IDENTITY CASCADE")
        )
    yield
    async with engine.connect() as conn:
        violations = (await conn.execute(INVARIANT_VIOLATIONS)).all()
    assert violations == [], f"users.balance != SUM(ledger.amount): {violations}"


@pytest.fixture
async def client(migrated_database: str) -> AsyncIterator[httpx.AsyncClient]:
    """HTTP client wired to the app in-process; no lifespan needed (research.md R3)."""
    app = create_app(database_url=migrated_database, pool_size=TEST_POOL_SIZE)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    await app.state.engine.dispose()
