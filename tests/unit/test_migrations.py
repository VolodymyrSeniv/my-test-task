"""migrations/env.py takes the database URL from Settings when the caller gives none."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


@pytest.fixture(autouse=True)
def no_configuration(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_migrations_without_database_url_fail_with_its_name() -> None:
    with pytest.raises(ValidationError, match="database_url"):
        command.upgrade(Config(str(ALEMBIC_INI)), "head")


def test_migrations_read_configuration_from_env_file(no_configuration: Path) -> None:
    """Settings, not os.environ, is the source: an invalid URL in .env is rejected by it."""
    (no_configuration / ".env").write_text("DATABASE_URL=postgresql://user:secret@localhost/db\n")

    with pytest.raises(ValidationError, match="database_url"):
        command.upgrade(Config(str(ALEMBIC_INI)), "head")
