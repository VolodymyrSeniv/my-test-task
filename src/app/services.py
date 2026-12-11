"""Business operations. Each takes the request's session and never commits.

Every data change is a single SQL statement computed by PostgreSQL (constitution XI): no
reading a value into Python, changing it and writing it back.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Text, func, insert, literal, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.dml import Update

from app.domain import (
    CompleteDecision,
    GenerationConflict,
    GenerationNotFound,
    GenerationStatus,
    InsufficientCredits,
    OperationType,
    PaymentConflict,
    PaymentDetails,
    PaymentReplay,
    compare_payment,
    decide_complete,
)
from app.models import Generation, LedgerEntry, Payment, User

# Business events (NFR-003): one record each, named by the message, with the entity ids in
# `extra`; request_id is added to every record by app.log. Rejections are logged at the
# level of their HTTP mapping in app.errors (402 info, 409 warning).
logger = logging.getLogger(__name__)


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
            logger.warning("topup.conflict", extra={"user_id": user_id, "payment_id": payment_id})
            # Raising rolls the request transaction back, including a just-created user.
            raise PaymentConflict("payment_id was already used with a different user_id or amount")
        balance = (
            await session.execute(select(User.balance).where(User.id == user_id))
        ).scalar_one()
        logger.info("topup.duplicate", extra={"user_id": user_id, "payment_id": payment_id})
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
            user_id=user_id, type=OperationType.TOPUP, amount=amount, payment_id=payment_id
        )
    )
    logger.info(
        "topup.credited",
        extra={"user_id": user_id, "payment_id": payment_id, "amount": amount, "balance": balance},
    )
    return TopupResult(credited=True, balance=balance)


@dataclass(frozen=True)
class GenerationResult:
    id: uuid.UUID
    user_id: uuid.UUID
    status: GenerationStatus
    balance: int


async def start_generation(
    session: AsyncSession, user_id: uuid.UUID, cost: int
) -> GenerationResult:
    # One conditional UPDATE both checks and charges: concurrent requests queue on the row
    # lock and each re-checks `balance >= cost` after the previous one commits
    # (research.md R5). No row means not enough credits or no such user; nothing is written.
    balance = (
        await session.execute(
            update(User)
            .where(User.id == user_id, User.balance >= cost)
            .values(balance=User.balance - cost)
            .returning(User.balance)
        )
    ).scalar_one_or_none()
    if balance is None:
        logger.info("generation.insufficient_credits", extra={"user_id": user_id, "required": cost})
        raise InsufficientCredits("not enough credits to start a generation")
    generation = (
        await session.execute(
            insert(Generation).values(user_id=user_id).returning(Generation.id, Generation.status)
        )
    ).one()
    await session.execute(
        insert(LedgerEntry).values(
            user_id=user_id, type=OperationType.CHARGE, amount=-cost, generation_id=generation.id
        )
    )
    logger.info(
        "generation.charged",
        extra={
            "user_id": user_id,
            "generation_id": generation.id,
            "amount": cost,
            "balance": balance,
        },
    )
    return GenerationResult(
        id=generation.id,
        user_id=user_id,
        status=GenerationStatus(generation.status),
        balance=balance,
    )


@dataclass(frozen=True)
class CompleteResult:
    id: uuid.UUID
    user_id: uuid.UUID
    status: GenerationStatus


async def complete_generation(
    session: AsyncSession, generation_id: uuid.UUID, ok: bool
) -> CompleteResult:
    new_status = GenerationStatus.DONE if ok else GenerationStatus.FAILED
    # Only a pending generation moves: concurrent completes queue on the row lock and the
    # later ones find it no longer pending (research.md R6).
    user_id = (
        await session.execute(
            update(Generation)
            .where(Generation.id == generation_id, Generation.status == GenerationStatus.PENDING)
            .values(status=new_status, updated_at=func.now())
            .returning(Generation.user_id)
        )
    ).scalar_one_or_none()
    if user_id is None:
        return await _answer_finished(session, generation_id, ok)
    logger.info(
        f"generation.{new_status}", extra={"user_id": user_id, "generation_id": generation_id}
    )
    if not ok:
        # one(): every generation has a charge, so a refund that credits nobody is a bug and
        # must fail the transaction rather than pass silently.
        refund = (await session.execute(_refund_statement(generation_id))).one()
        logger.info(
            "credits.refunded",
            extra={
                "user_id": user_id,
                "generation_id": generation_id,
                "amount": refund.amount,
                "balance": refund.balance,
            },
        )
    return CompleteResult(id=generation_id, user_id=user_id, status=new_status)


async def _answer_finished(
    session: AsyncSession, generation_id: uuid.UUID, ok: bool
) -> CompleteResult:
    """complete() for a generation that is not pending (any more); writes nothing.

    Decides from the status committed now (data-model.md): a repeat of the same result is a
    no-op, a contradicting one is a conflict, a missing generation is not found.
    """
    current = (
        await session.execute(
            select(Generation.user_id, Generation.status).where(Generation.id == generation_id)
        )
    ).one_or_none()
    if current is None:
        raise GenerationNotFound("no generation with this id")
    status = GenerationStatus(current.status)
    decision = decide_complete(status, ok)
    if decision is CompleteDecision.CONFLICT:
        logger.warning(
            "generation.complete_conflict",
            extra={"generation_id": generation_id, "status": status, "ok": ok},
        )
        raise GenerationConflict(f"generation is already {status}")
    if decision is CompleteDecision.APPLY:
        # Still pending although the conditional UPDATE matched nothing: the data or the
        # locking is broken. Fail loudly instead of answering 200.
        raise RuntimeError(f"generation {generation_id} is pending but was not updated")
    logger.info(
        "generation.complete_noop",
        extra={"generation_id": generation_id, "status": status},
    )
    return CompleteResult(id=generation_id, user_id=current.user_id, status=status)


def _refund_statement(generation_id: uuid.UUID) -> Update:
    """Refund exactly what this generation was charged, in one statement (constitution XI).

    The amount is -amount of the generation's charge entry, not the current
    Settings.generation_cost: the price may have changed since the charge. PostgreSQL
    computes it; Python never reads it:

        WITH refund AS (
            INSERT INTO ledger (user_id, type, amount, generation_id)
            SELECT user_id, 'refund', -amount, generation_id FROM ledger
            WHERE generation_id = :id AND type = 'charge'
            RETURNING user_id, amount)
        UPDATE users SET balance = balance + refund.amount
        FROM refund WHERE users.id = refund.user_id
        RETURNING users.balance, refund.amount
    """
    charge = select(
        LedgerEntry.user_id,
        literal(OperationType.REFUND.value, Text),
        -LedgerEntry.amount,
        LedgerEntry.generation_id,
    ).where(LedgerEntry.generation_id == generation_id, LedgerEntry.type == OperationType.CHARGE)
    refund = (
        insert(LedgerEntry)
        .from_select(["user_id", "type", "amount", "generation_id"], charge)
        .returning(LedgerEntry.user_id, LedgerEntry.amount)
        .cte("refund")
    )
    return (
        update(User)
        .where(User.id == refund.c.user_id)
        .values(balance=User.balance + refund.c.amount)
        .returning(User.balance, refund.c.amount)
        # No ORM objects are loaded, so there is nothing to synchronize; with the default
        # strategy the ORM drops RETURNING on an UPDATE ... FROM a CTE.
        .execution_options(synchronize_session=False)
    )


@dataclass(frozen=True)
class OperationRecord:
    id: int
    type: OperationType
    amount: int
    payment_id: str | None
    generation_id: uuid.UUID | None
    created_at: datetime


@dataclass(frozen=True)
class BalanceResult:
    balance: int
    operations: list[OperationRecord]


async def get_balance(session: AsyncSession, user_id: uuid.UUID) -> BalanceResult:
    """Balance and history in one read-only query, newest first (constitution XI).

    SELECT u.balance, l.* FROM users u LEFT JOIN ledger l ON l.user_id = u.id
    WHERE u.id = :uid ORDER BY l.id DESC

    No row: an unknown user, balance 0 and no history; nothing is created (FR-017).
    """
    rows = (
        await session.execute(
            select(
                User.balance,
                LedgerEntry.id,
                LedgerEntry.type,
                LedgerEntry.amount,
                LedgerEntry.payment_id,
                LedgerEntry.generation_id,
                LedgerEntry.created_at,
            )
            .select_from(User)
            .outerjoin(LedgerEntry, LedgerEntry.user_id == User.id)
            .where(User.id == user_id)
            .order_by(LedgerEntry.id.desc())
        )
    ).all()
    if not rows:
        return BalanceResult(balance=0, operations=[])
    return BalanceResult(
        balance=rows[0].balance,
        operations=[
            OperationRecord(
                id=row.id,
                type=OperationType(row.type),
                amount=row.amount,
                payment_id=row.payment_id,
                generation_id=row.generation_id,
                created_at=row.created_at,
            )
            # LEFT JOIN gives one row of NULLs for a user without ledger entries.
            for row in rows
            if row.id is not None
        ],
    )
