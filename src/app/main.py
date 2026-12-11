"""Application factory. Run with ``uvicorn --factory app.main:create_app``."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import router
from app.domain import DomainError
from app.errors import error_info
from app.log import configure_logging, install_request_id_factory
from app.middleware import RequestIdMiddleware, report_expected_failure
from app.settings import Settings


async def _domain_error_handler(request: Request, exc: Exception) -> JSONResponse:
    # Does not log: the request log record takes its level from error_info (research.md R9).
    assert isinstance(exc, DomainError)
    info = error_info(exc)
    report_expected_failure(info.log_level)
    return JSONResponse(status_code=info.status, content={"detail": str(exc), "code": info.code})


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    # Logging runs for the whole life of the process; the queue is drained on shutdown.
    with configure_logging(settings.log_level):
        yield
        # Close pooled connections cleanly instead of dropping them when the loop stops.
        await app.state.engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the app; the engine is created here, not in lifespan (research.md R3).

    Without settings they are read now, at process start, so bad configuration stops the
    process before it serves anything (constitution XIV).
    """
    if settings is None:
        settings = Settings()
    engine = create_async_engine(str(settings.database_url), pool_size=settings.db_pool_size)
    app = FastAPI(title="Credits and generations", lifespan=_lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    app.include_router(router)
    app.add_exception_handler(DomainError, _domain_error_handler)
    app.add_middleware(RequestIdMiddleware)
    # Records carry request_id from the start, also without the lifespan (tests, caplog).
    install_request_id_factory()
    return app
