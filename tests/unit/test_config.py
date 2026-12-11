from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from app import config

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def test_missing_database_url_is_reported_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(RuntimeError, match="DATABASE_URL is not set"):
        config.database_url()


def test_migrations_without_database_url_fail_with_a_clear_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(RuntimeError, match="DATABASE_URL is not set"):
        command.upgrade(Config(str(ALEMBIC_INI)), "head")
