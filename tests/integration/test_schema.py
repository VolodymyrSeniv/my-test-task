"""The database itself rejects invalid data (data-model.md, constitution IX).

Each test runs in a transaction that is rolled back, so nothing it inserts survives.
"""

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

pytestmark = pytest.mark.integration

U1 = uuid.UUID("a11ce000-0000-4000-8000-000000000001")


@pytest.fixture
async def conn(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    async with engine.connect() as connection:
        transaction = await connection.begin()
        try:
            yield connection
        finally:
            await transaction.rollback()


async def _user_payment_generation(conn: AsyncConnection) -> uuid.UUID:
    await conn.execute(text(f"INSERT INTO users (id) VALUES ('{U1}')"))
    await conn.execute(
        text(f"INSERT INTO payments (payment_id, user_id, amount) VALUES ('p1', '{U1}', 100)")
    )
    result = await conn.execute(
        text(f"INSERT INTO generations (user_id) VALUES ('{U1}') RETURNING id")
    )
    generation_id: uuid.UUID = result.scalar_one()
    return generation_id


async def _insert_ledger(
    conn: AsyncConnection,
    type_: str,
    amount: int,
    payment_id: str | None,
    generation_id: uuid.UUID | None,
) -> None:
    await conn.execute(
        text(
            "INSERT INTO ledger (user_id, type, amount, payment_id, generation_id) "
            f"VALUES ('{U1}', :type, :amount, :payment_id, :generation_id)"
        ),
        {"type": type_, "amount": amount, "payment_id": payment_id, "generation_id": generation_id},
    )


async def test_new_user_starts_with_zero_balance_and_generation_is_pending(
    conn: AsyncConnection,
) -> None:
    generation_id = await _user_payment_generation(conn)

    balance = (
        await conn.execute(text(f"SELECT balance FROM users WHERE id = '{U1}'"))
    ).scalar_one()
    status = (
        await conn.execute(
            text("SELECT status FROM generations WHERE id = :id"), {"id": generation_id}
        )
    ).scalar_one()

    assert balance == 0
    assert status == "pending"


async def test_user_id_must_be_a_uuid(conn: AsyncConnection) -> None:
    with pytest.raises(DBAPIError):
        await conn.execute(text("INSERT INTO users (id) VALUES ('alice')"))


async def test_balance_cannot_go_negative(conn: AsyncConnection) -> None:
    await conn.execute(text(f"INSERT INTO users (id) VALUES ('{U1}')"))

    with pytest.raises(IntegrityError):
        await conn.execute(text(f"UPDATE users SET balance = balance - 1 WHERE id = '{U1}'"))


@pytest.mark.parametrize("amount", [0, -1])
async def test_payment_amount_must_be_positive(conn: AsyncConnection, amount: int) -> None:
    await conn.execute(text(f"INSERT INTO users (id) VALUES ('{U1}')"))

    with pytest.raises(IntegrityError):
        await conn.execute(
            text(f"INSERT INTO payments (payment_id, user_id, amount) VALUES ('p1', '{U1}', :a)"),
            {"a": amount},
        )


async def test_payment_id_is_unique(conn: AsyncConnection) -> None:
    await _user_payment_generation(conn)

    with pytest.raises(IntegrityError):
        await conn.execute(
            text(f"INSERT INTO payments (payment_id, user_id, amount) VALUES ('p1', '{U1}', 100)")
        )


async def test_generation_status_is_restricted(conn: AsyncConnection) -> None:
    generation_id = await _user_payment_generation(conn)

    with pytest.raises(IntegrityError):
        await conn.execute(
            text("UPDATE generations SET status = 'cancelled' WHERE id = :id"),
            {"id": generation_id},
        )


@pytest.mark.parametrize(
    ("type_", "amount", "with_payment", "with_generation"),
    [
        pytest.param("bonus", 10, False, False, id="unknown-type"),
        pytest.param("topup", -100, True, False, id="topup-negative"),
        pytest.param("topup", 100, False, False, id="topup-without-payment"),
        pytest.param("topup", 100, True, True, id="topup-with-generation"),
        pytest.param("charge", 10, False, True, id="charge-positive"),
        pytest.param("charge", -10, False, False, id="charge-without-generation"),
        pytest.param("charge", -10, True, True, id="charge-with-payment"),
        pytest.param("refund", -10, False, True, id="refund-negative"),
        pytest.param("refund", 10, False, False, id="refund-without-generation"),
        pytest.param("refund", 10, True, True, id="refund-with-payment"),
    ],
)
async def test_ledger_rejects_inconsistent_type_sign_and_reference(
    conn: AsyncConnection,
    type_: str,
    amount: int,
    with_payment: bool,
    with_generation: bool,
) -> None:
    generation_id = await _user_payment_generation(conn)

    with pytest.raises(IntegrityError):
        await _insert_ledger(
            conn,
            type_,
            amount,
            "p1" if with_payment else None,
            generation_id if with_generation else None,
        )


@pytest.mark.parametrize(
    ("type_", "amount", "with_payment"),
    [
        pytest.param("topup", 100, True, id="second-topup-for-payment"),
        pytest.param("charge", -10, False, id="second-charge-for-generation"),
        pytest.param("refund", 10, False, id="second-refund-for-generation"),
    ],
)
async def test_ledger_operation_happens_once_per_source(
    conn: AsyncConnection, type_: str, amount: int, with_payment: bool
) -> None:
    generation_id = await _user_payment_generation(conn)
    payment_id = "p1" if with_payment else None
    reference = None if with_payment else generation_id
    await _insert_ledger(conn, type_, amount, payment_id, reference)

    with pytest.raises(IntegrityError):
        await _insert_ledger(conn, type_, amount, payment_id, reference)
