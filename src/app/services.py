"""Business operations. Each takes the request's session and never commits.

Every data change is a single SQL statement computed by PostgreSQL (constitution XI): no
reading a value into Python, changing it and writing it back.
"""

from dataclasses import dataclass

from sqlalchemy import insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import LedgerEntry, Payment, User


@dataclass(frozen=True)
class TopupResult:
    credited: bool
    balance: int


async def topup(session: AsyncSession, user_id: str, payment_id: str, amount: int) -> TopupResult:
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
