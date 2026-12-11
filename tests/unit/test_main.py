"""create_app wiring that needs no database: creating an engine does not connect."""

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.main import create_app

URL = "postgresql+asyncpg://user:secret@localhost:5432/credits_test"


def test_settings_come_from_environment_when_not_given(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("DB_POOL_SIZE", "7")

    app = create_app()

    assert app.state.engine.url.render_as_string(hide_password=False) == URL
    assert app.state.engine.pool.size() == 7


def test_explicit_pool_size_zero_is_not_replaced_by_the_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DB_POOL_SIZE", "7")

    app = create_app(database_url=URL, pool_size=0)

    assert app.state.engine.pool.size() == 0


async def test_engine_is_disposed_on_shutdown(monkeypatch: pytest.MonkeyPatch) -> None:
    disposed: list[AsyncEngine] = []

    async def record_dispose(self: AsyncEngine, close: bool = True) -> None:
        disposed.append(self)

    monkeypatch.setattr(AsyncEngine, "dispose", record_dispose)
    app = create_app(database_url=URL, pool_size=1)

    async with app.router.lifespan_context(app):
        assert disposed == []

    assert disposed == [app.state.engine]
