"""Application factory. Run with ``uvicorn --factory app.main:create_app``."""

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import config
from app.api import router


def create_app(database_url: str | None = None, pool_size: int | None = None) -> FastAPI:
    """Build the app; the engine is created here, not in lifespan (research.md R3)."""
    engine = create_async_engine(
        database_url or config.database_url(),
        pool_size=pool_size or config.db_pool_size(),
    )
    app = FastAPI(title="Credits and generations")
    app.state.engine = engine
    app.state.sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    app.include_router(router)
    return app
