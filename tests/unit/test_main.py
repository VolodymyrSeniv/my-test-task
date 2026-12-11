"""create_app wiring that needs no database: creating an engine does not connect."""

from collections.abc import MutableMapping
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.main import create_app
from app.settings import Settings
from tests.settings import make_settings

URL = "postgresql+asyncpg://user:secret@localhost:5432/credits_test"


@pytest.fixture
def no_configuration(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No DATABASE_URL in the environment and no .env in the working directory."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)


def test_given_settings_configure_the_app() -> None:
    settings = make_settings(URL, db_pool_size=3)

    app = create_app(settings)

    assert app.state.settings is settings
    assert app.state.engine.url.render_as_string(hide_password=False) == URL
    assert app.state.engine.pool.size() == 3


@pytest.mark.usefixtures("no_configuration")
def test_settings_are_created_from_environment_when_not_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("DB_POOL_SIZE", "7")

    app = create_app()

    assert isinstance(app.state.settings, Settings)
    assert app.state.engine.url.render_as_string(hide_password=False) == URL
    assert app.state.engine.pool.size() == 7


@pytest.mark.usefixtures("no_configuration")
def test_missing_configuration_fails_when_the_app_is_created() -> None:
    with pytest.raises(ValidationError, match="database_url"):
        create_app()


async def test_engine_is_disposed_on_shutdown(monkeypatch: pytest.MonkeyPatch) -> None:
    disposed: list[AsyncEngine] = []

    async def record_dispose(self: AsyncEngine, close: bool = True) -> None:
        disposed.append(self)

    monkeypatch.setattr(AsyncEngine, "dispose", record_dispose)
    app = create_app(make_settings(URL, db_pool_size=1))

    async with app.router.lifespan_context(app):
        assert disposed == []

    assert disposed == [app.state.engine]


async def test_lifespan_protocol_passes_through_the_middleware_stack() -> None:
    """Under uvicorn, startup and shutdown arrive as ASGI lifespan messages through every
    middleware; an HTTP-only middleware must let them through."""
    app = create_app(make_settings(URL, db_pool_size=1))
    incoming = [{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}]
    sent: list[str] = []

    async def receive() -> dict[str, str]:
        return incoming.pop(0)

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message["type"])

    await app({"type": "lifespan", "asgi": {"version": "3.0"}, "state": {}}, receive, send)

    assert sent == ["lifespan.startup.complete", "lifespan.shutdown.complete"]
