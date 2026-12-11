import asyncio
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration


async def _rows(engine: AsyncEngine, sql: str) -> list[tuple[Any, ...]]:
    """Read through the test's own engine: a separate connection from the app's."""
    async with engine.connect() as conn:
        return [tuple(row) for row in (await conn.execute(text(sql))).all()]


async def test_topup_credits_balance_and_records_ledger_entry(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    response = await client.post(
        "/topup", json={"user_id": "alice", "payment_id": "pay-1", "amount": 100}
    )

    assert response.status_code == 200
    assert response.json() == {
        "user_id": "alice",
        "payment_id": "pay-1",
        "credited": True,
        "balance": 100,
    }
    # Read right after the response from another connection: the transaction must already
    # be committed when the response is sent (research.md R3).
    assert await _rows(engine, "SELECT id, balance FROM users") == [("alice", 100)]
    assert await _rows(engine, "SELECT payment_id, user_id, amount FROM payments") == [
        ("pay-1", "alice", 100)
    ]
    assert await _rows(
        engine, "SELECT user_id, type, amount, payment_id, generation_id FROM ledger"
    ) == [("alice", "topup", 100, "pay-1", None)]


async def test_topups_with_different_payments_add_up(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    await client.post("/topup", json={"user_id": "alice", "payment_id": "pay-1", "amount": 100})
    response = await client.post(
        "/topup", json={"user_id": "alice", "payment_id": "pay-2", "amount": 50}
    )

    assert response.status_code == 200
    assert response.json()["balance"] == 150
    assert await _rows(engine, "SELECT amount FROM ledger ORDER BY id") == [(100,), (50,)]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({"user_id": "alice", "payment_id": "pay-1", "amount": 0}, id="zero"),
        pytest.param({"user_id": "alice", "payment_id": "pay-1", "amount": 1.5}, id="fraction"),
        pytest.param({"user_id": "alice", "payment_id": "pay-1"}, id="missing-amount"),
    ],
)
async def test_invalid_topup_returns_422_and_changes_nothing(
    client: httpx.AsyncClient, engine: AsyncEngine, body: dict[str, Any]
) -> None:
    response = await client.post("/topup", json=body)

    assert response.status_code == 422
    for table in ("users", "payments", "ledger"):
        assert await _rows(engine, f"SELECT * FROM {table}") == []


async def test_replayed_topup_does_not_credit_again(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    body = {"user_id": "alice", "payment_id": "pay-1", "amount": 100}
    await client.post("/topup", json=body)

    response = await client.post("/topup", json=body)

    assert response.status_code == 200
    assert response.json() == {
        "user_id": "alice",
        "payment_id": "pay-1",
        "credited": False,
        "balance": 100,
    }
    assert await _rows(engine, "SELECT balance FROM users") == [(100,)]
    assert await _rows(engine, "SELECT count(*) FROM ledger") == [(1,)]


async def test_concurrent_identical_topups_credit_exactly_once(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    body = {"user_id": "alice", "payment_id": "pay-1", "amount": 100}

    responses = await asyncio.gather(*(client.post("/topup", json=body) for _ in range(20)))

    assert [r.status_code for r in responses] == [200] * 20
    assert sum(r.json()["credited"] for r in responses) == 1
    assert {r.json()["balance"] for r in responses} == {100}
    assert await _rows(engine, "SELECT balance FROM users") == [(100,)]
    assert await _rows(engine, "SELECT count(*) FROM payments") == [(1,)]
    assert await _rows(engine, "SELECT count(*) FROM ledger") == [(1,)]


@pytest.mark.parametrize(
    "replay",
    [
        pytest.param({"user_id": "bob", "payment_id": "pay-1", "amount": 100}, id="other-user"),
        pytest.param({"user_id": "alice", "payment_id": "pay-1", "amount": 50}, id="other-amount"),
    ],
)
async def test_payment_id_reused_with_different_data_returns_409(
    client: httpx.AsyncClient, engine: AsyncEngine, replay: dict[str, Any]
) -> None:
    await client.post("/topup", json={"user_id": "alice", "payment_id": "pay-1", "amount": 100})

    response = await client.post("/topup", json=replay)

    assert response.status_code == 409
    assert response.json()["code"] == "payment_conflict"
    assert isinstance(response.json()["detail"], str)
    # Nothing changed, and the new user_id "bob" was not created (FR-005).
    assert await _rows(engine, "SELECT id, balance FROM users") == [("alice", 100)]
    assert await _rows(engine, "SELECT payment_id, user_id, amount FROM payments") == [
        ("pay-1", "alice", 100)
    ]
    assert await _rows(engine, "SELECT count(*) FROM ledger") == [(1,)]
