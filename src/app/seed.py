"""Demo data for alice, bob and carol (FR-021...FR-026, research.md R12).

Run with `python -m app.seed`; docker/entrypoint.sh does so when SEED_DEMO_DATA=true.
"""

import asyncio
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app import services
from app.log import configure_logging
from app.settings import Settings

# Different from migrations/env.py's MIGRATION_LOCK_KEY.
SEED_LOCK_KEY = 72_163_002

ALICE = uuid.UUID("a11ce000-0000-4000-8000-000000000001")
BOB = uuid.UUID("b0b00000-0000-4000-8000-000000000002")
CAROL = uuid.UUID("ca201000-0000-4000-8000-000000000003")


async def seed(session: AsyncSession, generation_cost: int) -> None:
    """Create the demo data once, in the caller's transaction; never commits.

    Everything goes through the same services as the API (FR-023), so every balance, ledger
    and logging rule applies. Fixed payment_ids make a re-run a replay that credits nothing
    (FR-024); carol's generations are created only when her topup was credited in this run.
    The transaction-level advisory lock serializes concurrent instances (FR-025) and is
    released by the caller's commit or rollback, so the whole seed stays atomic (FR-026).
    """
    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": SEED_LOCK_KEY})
    # Amounts follow the configured cost c, so the scenario holds for any GENERATION_COST:
    # bob can afford exactly one generation, carol all three (one is refunded). At the
    # default c = 10 this is FR-021's 100 / 10 / 45 -> balances 100 / 10 / 25.
    await services.topup(session, ALICE, "demo-alice-1", 100)
    await services.topup(session, BOB, "demo-bob-1", generation_cost)
    carol = await services.topup(session, CAROL, "demo-carol-1", 3 * generation_cost + 15)
    if not carol.credited:
        return
    await services.start_generation(session, CAROL, generation_cost)  # stays pending
    done = await services.start_generation(session, CAROL, generation_cost)
    failed = await services.start_generation(session, CAROL, generation_cost)
    await services.complete_generation(session, done.id, ok=True)
    await services.complete_generation(session, failed.id, ok=False)


async def run() -> None:
    """Entry point without asyncio.run, so tests can await it."""
    settings = Settings()  # first: bad configuration stops the seed before anything else
    with configure_logging(settings.log_level):
        # One-shot script with a single connection: no pool (DB_POOL_SIZE is the API's).
        engine = create_async_engine(str(settings.database_url), poolclass=NullPool)
        try:
            sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
            # One transaction for the whole seed: committed on success, rolled back on error.
            async with sessionmaker() as session, session.begin():
                await seed(session, settings.generation_cost)
        finally:
            await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
