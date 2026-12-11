"""create_app wiring that needs no database: creating an engine does not connect."""

import pytest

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
