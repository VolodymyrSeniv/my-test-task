import asyncio
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.orm import SessionTransaction

from app.main import create_app
from tests.settings import make_settings

pytestmark = pytest.mark.integration

ALICE = uuid.UUID("a11ce000-0000-4000-8000-000000000001")
BOB = uuid.UUID("b0b00000-0000-4000-8000-000000000002")


async def _rows(engine: AsyncEngine, sql: str) -> list[tuple[Any, ...]]:
    """Read through the test's own engine: a separate connection from the app's."""
    async with engine.connect() as conn:
        return [tuple(row) for row in (await conn.execute(text(sql))).all()]


async def test_topup_credits_balance_and_records_ledger_entry(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    response = await client.post(
        "/topup", json={"user_id": str(ALICE), "payment_id": "pay-1", "amount": 100}
    )

    assert response.status_code == 200
    assert response.json() == {
        "user_id": str(ALICE),
        "payment_id": "pay-1",
        "credited": True,
        "balance": 100,
    }
    # Read from another connection. Not proof that the commit precedes the response:
    # httpx.ASGITransport returns only after the app has fully finished. See
    # test_failed_commit_never_returns_200 for that.
    assert await _rows(engine, "SELECT id, balance FROM users") == [(ALICE, 100)]
    assert await _rows(engine, "SELECT payment_id, user_id, amount FROM payments") == [
        ("pay-1", ALICE, 100)
    ]
    assert await _rows(
        engine, "SELECT user_id, type, amount, payment_id, generation_id FROM ledger"
    ) == [(ALICE, "topup", 100, "pay-1", None)]


async def test_topups_with_different_payments_add_up(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    await client.post("/topup", json={"user_id": str(ALICE), "payment_id": "pay-1", "amount": 100})
    response = await client.post(
        "/topup", json={"user_id": str(ALICE), "payment_id": "pay-2", "amount": 50}
    )

    assert response.status_code == 200
    assert response.json()["balance"] == 150
    assert await _rows(engine, "SELECT amount FROM ledger ORDER BY id") == [(100,), (50,)]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({"user_id": str(ALICE), "payment_id": "pay-1", "amount": 0}, id="zero"),
        pytest.param({"user_id": str(ALICE), "payment_id": "pay-1", "amount": 1.5}, id="fraction"),
        pytest.param({"user_id": str(ALICE), "payment_id": "pay-1"}, id="missing-amount"),
        pytest.param(
            {"user_id": str(ALICE), "payment_id": "pay-1", "amount": 1_000_000_001},
            id="above-default-limit",
        ),
        pytest.param({"user_id": "alice", "payment_id": "pay-1", "amount": 10}, id="user-not-uuid"),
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
    body = {"user_id": str(ALICE), "payment_id": "pay-1", "amount": 100}
    await client.post("/topup", json=body)

    response = await client.post("/topup", json=body)

    assert response.status_code == 200
    assert response.json() == {
        "user_id": str(ALICE),
        "payment_id": "pay-1",
        "credited": False,
        "balance": 100,
    }
    assert await _rows(engine, "SELECT balance FROM users") == [(100,)]
    assert await _rows(engine, "SELECT count(*) FROM ledger") == [(1,)]


async def test_concurrent_identical_topups_credit_exactly_once(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    body = {"user_id": str(ALICE), "payment_id": "pay-1", "amount": 100}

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
        pytest.param({"user_id": str(BOB), "payment_id": "pay-1", "amount": 100}, id="other-user"),
        pytest.param(
            {"user_id": str(ALICE), "payment_id": "pay-1", "amount": 50}, id="other-amount"
        ),
    ],
)
async def test_payment_id_reused_with_different_data_returns_409(
    client: httpx.AsyncClient, engine: AsyncEngine, replay: dict[str, Any]
) -> None:
    await client.post("/topup", json={"user_id": str(ALICE), "payment_id": "pay-1", "amount": 100})

    response = await client.post("/topup", json=replay)

    assert response.status_code == 409
    assert response.json()["code"] == "payment_conflict"
    assert isinstance(response.json()["detail"], str)
    # Nothing changed, and the new user_id "bob" was not created (FR-005).
    assert await _rows(engine, "SELECT id, balance FROM users") == [(ALICE, 100)]
    assert await _rows(engine, "SELECT payment_id, user_id, amount FROM payments") == [
        ("pay-1", ALICE, 100)
    ]
    assert await _rows(engine, "SELECT count(*) FROM ledger") == [(1,)]


async def test_failed_commit_never_returns_200(
    migrated_database: str, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The commit happens before the response is sent (research.md R3).

    If the dependency committed after sending (FastAPI's default "request" scope), the
    client would already have 200 when the commit fails. `async with session.begin()`
    commits through the sync SessionTransaction.commit, not AsyncSession.commit, so that is
    the method made to fail here.
    """

    def failing_commit(self: SessionTransaction) -> None:
        raise RuntimeError("commit failed")

    monkeypatch.setattr(SessionTransaction, "commit", failing_commit)
    app = create_app(make_settings(migrated_database, db_pool_size=5))
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/topup", json={"user_id": str(ALICE), "payment_id": "pay-1", "amount": 100}
        )
    await app.state.engine.dispose()

    assert response.status_code == 500
    for table in ("users", "payments", "ledger"):
        assert await _rows(engine, f"SELECT * FROM {table}") == []


async def test_user_id_in_any_standard_uuid_form_is_the_same_user(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    upper_braced = "{" + str(ALICE).upper() + "}"
    no_dashes = ALICE.hex

    first = await client.post(
        "/topup", json={"user_id": upper_braced, "payment_id": "pay-1", "amount": 100}
    )
    second = await client.post(
        "/topup", json={"user_id": no_dashes, "payment_id": "pay-2", "amount": 50}
    )

    assert first.json()["user_id"] == str(ALICE)
    assert second.json() == {
        "user_id": str(ALICE),
        "payment_id": "pay-2",
        "credited": True,
        "balance": 150,
    }
    assert await _rows(engine, "SELECT id, balance FROM users") == [(ALICE, 150)]


async def test_topup_limit_comes_from_settings(migrated_database: str, engine: AsyncEngine) -> None:
    app = create_app(make_settings(migrated_database, db_pool_size=5, max_topup_amount=100))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        too_much = await client.post(
            "/topup", json={"user_id": str(ALICE), "payment_id": "pay-1", "amount": 101}
        )
        at_limit = await client.post(
            "/topup", json={"user_id": str(ALICE), "payment_id": "pay-2", "amount": 100}
        )
    await app.state.engine.dispose()

    assert too_much.status_code == 422
    [error] = too_much.json()["detail"]
    assert error["loc"] == ["body", "amount"]
    assert error["type"] == "less_than_equal"
    assert at_limit.status_code == 200
    assert await _rows(engine, "SELECT payment_id, amount FROM ledger") == [("pay-2", 100)]
