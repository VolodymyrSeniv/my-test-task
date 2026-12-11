"""GET /balance (US4, contracts/http-api.md)."""

import uuid
from datetime import datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration

ALICE = uuid.UUID("a11ce000-0000-4000-8000-000000000001")
BOB = uuid.UUID("b0b00000-0000-4000-8000-000000000002")
GHOST = uuid.UUID("00000000-0000-4000-8000-0000000000ff")


async def _rows(engine: AsyncEngine, sql: str) -> list[tuple[Any, ...]]:
    async with engine.connect() as conn:
        return [tuple(row) for row in (await conn.execute(text(sql))).all()]


async def _topup(
    client: httpx.AsyncClient, user_id: uuid.UUID, payment_id: str, amount: int
) -> None:
    response = await client.post(
        "/topup", json={"user_id": str(user_id), "payment_id": payment_id, "amount": amount}
    )
    assert response.status_code == 200


async def test_balance_returns_current_balance_and_history_newest_first(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    """US4 scenario 1: topup +100, charge -10, refund +10 -> balance 100, three operations."""
    await _topup(client, ALICE, "pay-1", 100)
    started = await client.post("/generations", json={"user_id": str(ALICE)})
    generation_id = started.json()["id"]
    await client.post(f"/generations/{generation_id}/complete", json={"ok": False})

    response = await client.get("/balance", params={"user_id": str(ALICE)})

    assert response.status_code == 200
    body = response.json()
    assert body["user_id"] == str(ALICE)
    assert body["balance"] == 100
    ledger = await _rows(
        engine,
        "SELECT id, type, amount, payment_id, generation_id, created_at FROM ledger "
        "ORDER BY id DESC",
    )
    assert [
        {**operation, "created_at": datetime.fromisoformat(operation["created_at"])}
        for operation in body["operations"]
    ] == [
        {
            "id": id_,
            "type": type_,
            "amount": amount,
            "payment_id": payment_id,
            "generation_id": None if gen_id is None else str(gen_id),
            "created_at": created_at,
        }
        for id_, type_, amount, payment_id, gen_id, created_at in ledger
    ]
    assert [(o["type"], o["amount"]) for o in body["operations"]] == [
        ("refund", 10),
        ("charge", -10),
        ("topup", 100),
    ]
    assert body["operations"][0]["generation_id"] == generation_id
    assert body["operations"][2]["payment_id"] == "pay-1"


async def test_balance_equals_sum_of_operations_and_shows_only_this_user(
    client: httpx.AsyncClient,
) -> None:
    """US4 scenario 3, and another user's operations stay out of the history."""
    await _topup(client, ALICE, "pay-a1", 30)
    await _topup(client, BOB, "pay-b1", 50)
    await _topup(client, ALICE, "pay-a2", 7)
    for _ in range(2):
        await client.post("/generations", json={"user_id": str(ALICE)})

    body = (await client.get("/balance", params={"user_id": str(ALICE)})).json()

    assert body["balance"] == 17
    assert sum(o["amount"] for o in body["operations"]) == body["balance"]
    ids = [o["id"] for o in body["operations"]]
    assert ids == sorted(ids, reverse=True)
    assert [o["type"] for o in body["operations"]] == ["charge", "charge", "topup", "topup"]
    assert "pay-b1" not in {o["payment_id"] for o in body["operations"]}


async def test_unknown_user_has_zero_balance_and_nothing_is_written(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    response = await client.get("/balance", params={"user_id": str(GHOST)})

    assert response.status_code == 200
    assert response.json() == {"user_id": str(GHOST), "balance": 0, "operations": []}
    for table in ("users", "payments", "generations", "ledger"):
        assert await _rows(engine, f"SELECT * FROM {table}") == []


@pytest.mark.parametrize(
    "params",
    [
        pytest.param({}, id="missing"),
        pytest.param({"user_id": ""}, id="empty"),
        pytest.param({"user_id": "alice"}, id="not-uuid"),
        pytest.param({"user_id": str(ALICE)[:-1]}, id="truncated-uuid"),
    ],
)
async def test_invalid_user_id_returns_422(
    client: httpx.AsyncClient, params: dict[str, str]
) -> None:
    response = await client.get("/balance", params=params)

    assert response.status_code == 422


@pytest.mark.parametrize(
    "user_id",
    [
        pytest.param("{" + str(ALICE).upper() + "}", id="upper-braced"),
        pytest.param(ALICE.hex, id="no-dashes"),
        pytest.param(f"urn:uuid:{ALICE}", id="urn"),
    ],
)
async def test_user_id_in_any_standard_uuid_form_is_returned_canonical(
    client: httpx.AsyncClient, user_id: str
) -> None:
    await _topup(client, ALICE, "pay-1", 40)

    response = await client.get("/balance", params={"user_id": user_id})

    assert response.status_code == 200
    assert response.json()["user_id"] == str(ALICE)
    assert response.json()["balance"] == 40


async def test_user_without_ledger_entries_has_empty_history(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    """LEFT JOIN yields one row of NULL ledger columns; it is not an operation.

    The API never creates such a user (the row comes with its topup), so it is inserted
    directly here.
    """
    async with engine.begin() as conn:
        await conn.execute(text("INSERT INTO users (id) VALUES (:id)"), {"id": ALICE})

    response = await client.get("/balance", params={"user_id": str(ALICE)})

    assert response.json() == {"user_id": str(ALICE), "balance": 0, "operations": []}
