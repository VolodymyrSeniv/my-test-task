"""The ORM models describe exactly the schema the migrations build (research.md R2).

Alembic compares tables, columns, types, nullability, foreign keys and indexes. It does not
compare CHECK constraints (covered by test_schema.py) or expression indexes.
"""

from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from app.models import Base

pytestmark = pytest.mark.integration


def _diff(connection: Connection) -> list[Any]:
    diff: list[Any] = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    return diff


async def test_orm_metadata_matches_migrated_schema(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        diff = await conn.run_sync(_diff)

    assert diff == []
