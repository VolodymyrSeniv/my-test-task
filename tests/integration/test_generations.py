import asyncio
import uuid
from collections import Counter
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.main import create_app
from tests.settings import make_settings

pytestmark = pytest.mark.integration

ALICE = uuid.UUID("a11ce000-0000-4000-8000-000000000001")
GHOST = uuid.UUID("00000000-0000-4000-8000-0000000000ff")


async def _rows(engine: AsyncEngine, sql: str) -> list[tuple[Any, ...]]:
    async with engine.connect() as conn:
        return [tuple(row) for row in (await conn.execute(text(sql))).all()]


async def _topup(client: httpx.AsyncClient, user_id: uuid.UUID, amount: int) -> None:
    response = await client.post(
        "/topup", json={"user_id": str(user_id), "payment_id": f"pay-{user_id}", "amount": amount}
    )
    assert response.status_code == 200


async def test_start_generation_charges_10_and_creates_pending_task(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    await _topup(client, ALICE, 25)

    response = await client.post("/generations", json={"user_id": str(ALICE)})

    assert response.status_code == 201
    body = response.json()
    generation_id = uuid.UUID(body["id"])
    assert body == {
        "id": str(generation_id),
        "user_id": str(ALICE),
        "status": "pending",
        "balance": 15,
    }
    assert await _rows(engine, "SELECT id, user_id, status FROM generations") == [
        (generation_id, ALICE, "pending")
    ]
    assert await _rows(engine, "SELECT balance FROM users") == [(15,)]
    assert await _rows(
        engine, "SELECT type, amount, generation_id FROM ledger WHERE type = 'charge'"
    ) == [("charge", -10, generation_id)]


async def test_not_enough_credits_returns_402_and_changes_nothing(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    await _topup(client, ALICE, 9)

    response = await client.post("/generations", json={"user_id": str(ALICE)})

    assert response.status_code == 402
    assert response.json()["code"] == "insufficient_credits"
    assert await _rows(engine, "SELECT balance FROM users") == [(9,)]
    assert await _rows(engine, "SELECT count(*) FROM generations") == [(0,)]
    assert await _rows(engine, "SELECT type, amount, payment_id, generation_id FROM ledger") == [
        ("topup", 9, f"pay-{ALICE}", None)
    ]
    assert await _rows(engine, "SELECT count(*) FROM payments") == [(1,)]


async def test_unknown_user_gets_402_and_nothing_is_written(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    response = await client.post("/generations", json={"user_id": str(GHOST)})

    assert response.status_code == 402
    assert response.json()["code"] == "insufficient_credits"
    for table in ("users", "generations", "ledger"):
        assert await _rows(engine, f"SELECT * FROM {table}") == []


@pytest.mark.parametrize("user_id", ["", "alice"])
async def test_invalid_generation_request_returns_422(
    client: httpx.AsyncClient, user_id: str
) -> None:
    response = await client.post("/generations", json={"user_id": user_id})

    assert response.status_code == 422


async def test_concurrent_generations_never_overspend(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    """SC-001: 50 simultaneous requests with credits for 3 -> exactly 3 succeed."""
    await _topup(client, ALICE, 30)

    responses = await asyncio.gather(
        *(client.post("/generations", json={"user_id": str(ALICE)}) for _ in range(50))
    )

    assert Counter(r.status_code for r in responses) == {201: 3, 402: 47}
    assert await _rows(engine, "SELECT balance FROM users") == [(0,)]
    assert await _rows(engine, "SELECT count(*) FROM generations") == [(3,)]
    assert await _rows(engine, "SELECT count(*) FROM ledger WHERE type = 'charge'") == [(3,)]


async def test_generation_cost_comes_from_settings(
    migrated_database: str, engine: AsyncEngine
) -> None:
    app = create_app(make_settings(migrated_database, db_pool_size=5, generation_cost=7))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await _topup(client, ALICE, 10)
        charged = await client.post("/generations", json={"user_id": str(ALICE)})
        refused = await client.post("/generations", json={"user_id": str(ALICE)})
    await app.state.engine.dispose()

    assert charged.status_code == 201
    assert charged.json()["balance"] == 3
    assert refused.status_code == 402
    assert await _rows(engine, "SELECT amount FROM ledger WHERE type = 'charge'") == [(-7,)]
