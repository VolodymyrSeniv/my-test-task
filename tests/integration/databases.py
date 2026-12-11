"""Test database naming and creation for pytest-xdist workers (research.md R15)."""

from pathlib import Path

from alembic.config import Config
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine


def worker_database_url(base_url: str, worker_id: str) -> str:
    """URL of the worker's own database: the base name plus ``_<worker_id>``.

    Without xdist the worker id is "master" and the base database is used as is.
    """
    if worker_id == "master":
        return base_url
    url = make_url(base_url)
    return url.set(database=f"{url.database}_{worker_id}").render_as_string(hide_password=False)


ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def alembic_config(url: str) -> Config:
    """Alembic config pointing at url.

    The option goes through ConfigParser interpolation, so '%' (as in a percent-encoded
    password) must be doubled.
    """
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


def is_test_database(url: str) -> bool:
    """Only databases named *_test may be wiped by the test fixtures."""
    return (make_url(url).database or "").endswith("_test")


async def create_database_if_missing(base_url: str, url: str) -> None:
    """Create the worker database through the base one (CREATE DATABASE needs autocommit)."""
    if url == base_url:
        return
    name = make_url(url).database
    engine = create_async_engine(base_url, isolation_level="AUTOCOMMIT")
    async with engine.connect() as conn:
        exists = (
            await conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": name}
            )
        ).scalar_one_or_none()
        if exists is None:
            await conn.execute(text(f'CREATE DATABASE "{name}"'))
    await engine.dispose()
