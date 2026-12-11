"""Engine and the per-request transaction (Unit of Work, research.md R3)."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """One transaction per request: commit on success, rollback on any exception.

    Services never commit; they only execute statements on this session.
    """
    sessionmaker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with sessionmaker() as session, session.begin():
        yield session


# scope="function" closes the dependency (and so commits) before the response is sent.
# With the default "request" scope FastAPI sends the response first and commits after,
# so a client could see 200 for a transaction that then fails to commit.
Session = Annotated[AsyncSession, Depends(get_session, scope="function")]
