"""Business operations. Each takes the request's session and never commits.

Every data change is a single SQL statement computed by PostgreSQL (constitution XI): no
reading a value into Python, changing it and writing it back.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import PaymentConflict, PaymentDetails, PaymentReplay, compare_payment
from app.models import LedgerEntry, Payment, User


@dataclass(frozen=True)
class TopupResult:
    credited: bool
    balance: int


async def topup(
    session: AsyncSession, user_id: uuid.UUID, payment_id: str, amount: int
) -> TopupResult:
    # The user row must exist for the foreign keys; created only by a topup (FR-005).
    await session.execute(pg_insert(User).values(id=user_id).on_conflict_do_nothing())
    # The unique payment_id serializes concurrent replays: a second INSERT waits for the
    # first transaction and then does nothing (research.md R4).
    inserted = (
        await session.execute(
            pg_insert(Payment)
            .values(payment_id=payment_id, user_id=user_id, amount=amount)
            .on_conflict_do_nothing()
            .returning(Payment.payment_id)
        )
    ).scalar_one_or_none()
    if inserted is None:
        existing = (
            await session.execute(
                select(Payment.user_id, Payment.amount).where(Payment.payment_id == payment_id)
            )
        ).one()
        replay = compare_payment(
            PaymentDetails(existing.user_id, existing.amount), PaymentDetails(user_id, amount)
        )
        if replay is PaymentReplay.CONFLICT:
            # Raising rolls the request transaction back, including a just-created user.
            raise PaymentConflict("payment_id was already used with a different user_id or amount")
        balance = (
            await session.execute(select(User.balance).where(User.id == user_id))
        ).scalar_one()
        return TopupResult(credited=False, balance=balance)
    balance = (
        await session.execute(
            update(User)
            .where(User.id == user_id)
            .values(balance=User.balance + amount)
            .returning(User.balance)
        )
    ).scalar_one()
    await session.execute(
        insert(LedgerEntry).values(
            user_id=user_id, type="topup", amount=amount, payment_id=payment_id
        )
    )
    return TopupResult(credited=True, balance=balance)
