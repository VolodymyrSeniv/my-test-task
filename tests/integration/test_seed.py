"""Demo seed (FR-021...FR-026, research.md R12).

seed(session, generation_cost) runs inside the caller's transaction and never commits;
run() is the `python -m app.seed` entry point without asyncio.run.
"""

import asyncio
import logging
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.seed import run, seed

pytestmark = pytest.mark.integration

ALICE = uuid.UUID("a11ce000-0000-4000-8000-000000000001")
BOB = uuid.UUID("b0b00000-0000-4000-8000-000000000002")
CAROL = uuid.UUID("ca201000-0000-4000-8000-000000000003")

TABLES = ("users", "payments", "generations", "ledger")


async def _rows(engine: AsyncEngine, sql: str) -> list[tuple[Any, ...]]:
    async with engine.connect() as conn:
        return [tuple(row) for row in (await conn.execute(text(sql))).all()]


async def _seed_once(engine: AsyncEngine) -> None:
    """One seed run in its own session and transaction, as run() does."""
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    async with sessionmaker() as session, session.begin():
        await seed(session, generation_cost=10)


async def _snapshot(engine: AsyncEngine) -> dict[str, list[tuple[Any, ...]]]:
    return {
        "users": await _rows(engine, "SELECT id, balance FROM users ORDER BY id"),
        "payments": await _rows(
            engine, "SELECT payment_id, user_id, amount FROM payments ORDER BY payment_id"
        ),
        "generations": await _rows(
            engine, "SELECT id, user_id, status FROM generations ORDER BY id"
        ),
        "ledger": await _rows(
            engine,
            "SELECT id, user_id, type, amount, payment_id, generation_id FROM ledger ORDER BY id",
        ),
    }


async def _assert_demo_data(engine: AsyncEngine) -> None:
    """FR-021: alice 100, bob 10, carol 25 with one pending, one done, one failed."""
    assert await _rows(engine, "SELECT id, balance FROM users ORDER BY id") == [
        (ALICE, 100),
        (BOB, 10),
        (CAROL, 25),
    ]
    assert await _rows(
        engine, "SELECT payment_id, user_id, amount FROM payments ORDER BY payment_id"
    ) == [("demo-alice-1", ALICE, 100), ("demo-bob-1", BOB, 10), ("demo-carol-1", CAROL, 45)]
    assert await _rows(engine, "SELECT user_id, status FROM generations ORDER BY status") == [
        (CAROL, "done"),
        (CAROL, "failed"),
        (CAROL, "pending"),
    ]
    carol_ledger = await _rows(
        engine, f"SELECT type, amount FROM ledger WHERE user_id = '{CAROL}' ORDER BY id"
    )
    assert carol_ledger == [
        ("topup", 45),
        ("charge", -10),
        ("charge", -10),
        ("charge", -10),
        ("refund", 10),
    ]
    assert await _rows(engine, "SELECT count(*) FROM ledger") == [(7,)]


async def test_seed_creates_the_demo_data(engine: AsyncEngine) -> None:
    await _seed_once(engine)

    await _assert_demo_data(engine)


async def test_second_run_changes_nothing(engine: AsyncEngine) -> None:
    """FR-024: a container restart re-runs the seed; nothing is credited or created again."""
    await _seed_once(engine)
    before = await _snapshot(engine)

    await _seed_once(engine)

    assert await _snapshot(engine) == before


async def test_concurrent_runs_create_the_data_once(engine: AsyncEngine) -> None:
    """FR-025: two instances starting at once, each in its own session."""
    await asyncio.gather(_seed_once(engine), _seed_once(engine))

    await _assert_demo_data(engine)


async def test_seed_is_atomic(engine: AsyncEngine) -> None:
    """FR-026: seed and the services never commit; a failure after seed undoes everything."""
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)

    with pytest.raises(RuntimeError, match="failure after seed"):
        async with sessionmaker() as session, session.begin():
            await seed(session, generation_cost=10)
            raise RuntimeError("failure after seed")

    for table in TABLES:
        assert await _rows(engine, f"SELECT count(*) FROM {table}") == [(0,)]


async def test_seed_goes_through_the_services(
    engine: AsyncEngine, caplog: pytest.LogCaptureFixture
) -> None:
    """FR-023: the same service functions as the API, so their business events appear;
    a second run only replays the topups."""
    caplog.set_level(logging.INFO, logger="app.services")

    await _seed_once(engine)
    first = Counter(r.getMessage() for r in caplog.records if r.name == "app.services")
    caplog.clear()
    await _seed_once(engine)
    second = Counter(r.getMessage() for r in caplog.records if r.name == "app.services")

    assert first == {
        "topup.credited": 3,
        "generation.charged": 3,
        "generation.done": 1,
        "generation.failed": 1,
        "credits.refunded": 1,
    }
    assert second == {"topup.duplicate": 3}


async def test_run_seeds_the_database_from_settings(
    migrated_database: str,
    engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """SC-009: the entry point reads DATABASE_URL through Settings and seeds that database."""
    # Only DATABASE_URL: an exported GENERATION_COST or LOG_LEVEL must not change the result.
    for name in ("DB_POOL_SIZE", "LOG_LEVEL", "GENERATION_COST", "MAX_TOPUP_AMOUNT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATABASE_URL", migrated_database)
    monkeypatch.chdir(tmp_path)  # no developer .env

    await run()

    await _assert_demo_data(engine)


async def test_demo_scenario_holds_for_a_configured_generation_cost(engine: AsyncEngine) -> None:
    """With GENERATION_COST=20 the seed must still succeed (a failed seed stops the app
    container) and keep the scenario: bob has exactly one generation's worth, carol can run
    all three. Amounts follow the cost: bob = c, carol = 3c + 15 -> 10 / 45 at c = 10."""
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    async with sessionmaker() as session, session.begin():
        await seed(session, generation_cost=20)

    assert await _rows(engine, "SELECT id, balance FROM users ORDER BY id") == [
        (ALICE, 100),
        (BOB, 20),
        (CAROL, 35),
    ]
    assert await _rows(engine, "SELECT payment_id, amount FROM payments ORDER BY payment_id") == [
        ("demo-alice-1", 100),
        ("demo-bob-1", 20),
        ("demo-carol-1", 75),
    ]
    assert await _rows(
        engine, f"SELECT type, amount FROM ledger WHERE user_id = '{CAROL}' ORDER BY id"
    ) == [("topup", 75), ("charge", -20), ("charge", -20), ("charge", -20), ("refund", 20)]
