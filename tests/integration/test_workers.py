"""Each pytest-xdist worker runs against its own database (research.md R15)."""

import os

import pytest
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration


async def test_each_worker_uses_its_own_database(engine: AsyncEngine, worker_id: str) -> None:
    base = make_url(os.environ["TEST_DATABASE_URL"]).database
    expected = base if worker_id == "master" else f"{base}_{worker_id}"

    async with engine.connect() as conn:
        current = (await conn.execute(text("SELECT current_database()"))).scalar_one()

    assert current == expected
