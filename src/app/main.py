"""Application factory. Run with ``uvicorn --factory app.main:create_app``."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import config
from app.api import router
from app.domain import DomainError
from app.errors import error_info


async def _domain_error_handler(request: Request, exc: Exception) -> JSONResponse:
    # Does not log: the request log record takes its level from error_info (research.md R9).
    assert isinstance(exc, DomainError)
    info = error_info(exc)
    return JSONResponse(status_code=info.status, content={"detail": str(exc), "code": info.code})


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    yield
    # Close pooled connections cleanly instead of dropping them when the loop stops.
    await app.state.engine.dispose()


def create_app(database_url: str | None = None, pool_size: int | None = None) -> FastAPI:
    """Build the app; the engine is created here, not in lifespan (research.md R3)."""
    engine = create_async_engine(
        database_url if database_url is not None else config.database_url(),
        pool_size=pool_size if pool_size is not None else config.db_pool_size(),
    )
    app = FastAPI(title="Credits and generations", lifespan=_lifespan)
    app.state.engine = engine
    app.state.sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    app.include_router(router)
    app.add_exception_handler(DomainError, _domain_error_handler)
    return app
