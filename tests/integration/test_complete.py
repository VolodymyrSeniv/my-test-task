"""POST /generations/{id}/complete (US3, contracts/http-api.md)."""

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.main import create_app
from tests.settings import make_settings

pytestmark = pytest.mark.integration

ALICE = uuid.UUID("a11ce000-0000-4000-8000-000000000001")


async def _rows(engine: AsyncEngine, sql: str) -> list[tuple[Any, ...]]:
    async with engine.connect() as conn:
        return [tuple(row) for row in (await conn.execute(text(sql))).all()]


async def _pending_generation(client: httpx.AsyncClient, credits: int = 25) -> uuid.UUID:
    """A topped-up ALICE with one pending generation (10 credits charged)."""
    topup = await client.post(
        "/topup", json={"user_id": str(ALICE), "payment_id": "pay-1", "amount": credits}
    )
    assert topup.status_code == 200
    started = await client.post("/generations", json={"user_id": str(ALICE)})
    assert started.status_code == 201
    return uuid.UUID(started.json()["id"])


async def test_complete_with_ok_true_marks_generation_done(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    generation_id = await _pending_generation(client)

    response = await client.post(f"/generations/{generation_id}/complete", json={"ok": True})

    assert response.status_code == 200
    assert response.json() == {"id": str(generation_id), "user_id": str(ALICE), "status": "done"}
    assert await _rows(engine, "SELECT status FROM generations") == [("done",)]
    assert await _rows(engine, "SELECT balance FROM users") == [(15,)]
    assert await _rows(engine, "SELECT type FROM ledger ORDER BY id") == [("topup",), ("charge",)]


async def test_status_change_updates_updated_at(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    generation_id = await _pending_generation(client)

    await client.post(f"/generations/{generation_id}/complete", json={"ok": True})

    assert await _rows(engine, "SELECT updated_at > created_at FROM generations") == [(True,)]


async def test_complete_with_ok_false_fails_generation_and_refunds_credits(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    generation_id = await _pending_generation(client)

    response = await client.post(f"/generations/{generation_id}/complete", json={"ok": False})

    assert response.status_code == 200
    assert response.json() == {
        "id": str(generation_id),
        "user_id": str(ALICE),
        "status": "failed",
    }
    assert await _rows(engine, "SELECT status FROM generations") == [("failed",)]
    assert await _rows(engine, "SELECT balance FROM users") == [(25,)]
    assert await _rows(
        engine, "SELECT user_id, amount, generation_id FROM ledger WHERE type = 'refund'"
    ) == [(ALICE, 10, generation_id)]


async def test_refund_equals_the_charge_even_if_the_cost_changed(
    migrated_database: str, engine: AsyncEngine
) -> None:
    """The refund is the generation's own charge, not the current GENERATION_COST."""
    before = create_app(make_settings(migrated_database, db_pool_size=2, generation_cost=10))
    after = create_app(make_settings(migrated_database, db_pool_size=2, generation_cost=25))
    async with (
        httpx.AsyncClient(transport=httpx.ASGITransport(app=before), base_url="http://t") as old,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=after), base_url="http://t") as new,
    ):
        generation_id = await _pending_generation(old, credits=25)
        response = await new.post(f"/generations/{generation_id}/complete", json={"ok": False})
    await before.state.engine.dispose()
    await after.state.engine.dispose()

    assert response.status_code == 200
    assert await _rows(engine, "SELECT balance FROM users") == [(25,)]
    assert await _rows(engine, "SELECT amount FROM ledger WHERE type = 'refund'") == [(10,)]


@pytest.mark.parametrize(
    ("path_id", "body"),
    [
        pytest.param("not-a-uuid", {"ok": True}, id="id-not-uuid"),
        pytest.param(str(uuid.uuid4()), {"ok": "true"}, id="ok-string"),
        pytest.param(str(uuid.uuid4()), {}, id="ok-missing"),
    ],
)
async def test_invalid_complete_request_returns_422(
    client: httpx.AsyncClient, path_id: str, body: dict[str, Any]
) -> None:
    response = await client.post(f"/generations/{path_id}/complete", json=body)

    assert response.status_code == 422
