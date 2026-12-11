"""Settings: the only source of configuration (constitution XIV, research.md R10)."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.settings import Settings

URL = "postgresql+asyncpg://user:secret@localhost:5432/credits"
SETTINGS_VARIABLES = (
    "DATABASE_URL",
    "DB_POOL_SIZE",
    "LOG_LEVEL",
    "GENERATION_COST",
    "MAX_TOPUP_AMOUNT",
)


@pytest.fixture(autouse=True)
def isolated_configuration(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """No configuration from the developer's shell or their .env in the working directory."""
    for name in SETTINGS_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_values_come_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("DB_POOL_SIZE", "7")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("GENERATION_COST", "25")
    monkeypatch.setenv("MAX_TOPUP_AMOUNT", "500")

    settings = Settings()

    assert str(settings.database_url) == URL
    assert settings.db_pool_size == 7
    assert settings.log_level == "DEBUG"
    assert settings.generation_cost == 25
    assert settings.max_topup_amount == 500


def test_only_database_url_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", URL)

    settings = Settings()

    assert settings.db_pool_size == 10
    assert settings.log_level == "INFO"
    assert settings.generation_cost == 10
    assert settings.max_topup_amount == 1_000_000_000


def test_missing_database_url_is_reported_by_name() -> None:
    with pytest.raises(ValidationError, match=r"database_url\n\s+Field required"):
        Settings()


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        pytest.param("DATABASE_URL", "not a url", id="url-garbage"),
        pytest.param("DATABASE_URL", "postgresql://user:secret@localhost/db", id="url-no-asyncpg"),
        pytest.param("DATABASE_URL", "mysql+aiomysql://user:secret@localhost/db", id="url-mysql"),
        pytest.param("DB_POOL_SIZE", "0", id="pool-zero"),
        pytest.param("DB_POOL_SIZE", "ten", id="pool-not-int"),
        pytest.param("LOG_LEVEL", "VERBOSE", id="log-level-unknown"),
        pytest.param("GENERATION_COST", "0", id="cost-zero"),
        pytest.param("MAX_TOPUP_AMOUNT", "-1", id="topup-limit-negative"),
        # Above 1e9 a topup or charge could overflow BIGINT and fail with 500 (spec Assumptions).
        pytest.param("MAX_TOPUP_AMOUNT", "1000000001", id="topup-limit-above-bigint-safe"),
        pytest.param("GENERATION_COST", "1000000001", id="cost-above-bigint-safe"),
    ],
)
def test_invalid_value_is_rejected_by_name(
    monkeypatch: pytest.MonkeyPatch, variable: str, value: str
) -> None:
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv(variable, value)

    with pytest.raises(ValidationError, match=variable.lower()):
        Settings()


def test_values_come_from_env_file(isolated_configuration: Path) -> None:
    (isolated_configuration / ".env").write_text(f"DATABASE_URL={URL}\nDB_POOL_SIZE=3\n")

    settings = Settings()

    assert str(settings.database_url) == URL
    assert settings.db_pool_size == 3


def test_environment_overrides_env_file(
    monkeypatch: pytest.MonkeyPatch, isolated_configuration: Path
) -> None:
    (isolated_configuration / ".env").write_text(f"DATABASE_URL={URL}\nDB_POOL_SIZE=3\n")
    monkeypatch.setenv("DB_POOL_SIZE", "7")

    assert Settings().db_pool_size == 7


def test_unknown_key_in_env_file_is_rejected(isolated_configuration: Path) -> None:
    (isolated_configuration / ".env").write_text(f"DATABASE_URL={URL}\nDB_POOL_SZE=3\n")

    with pytest.raises(ValidationError, match="db_pool_sze"):
        Settings()


def test_unknown_argument_is_rejected() -> None:
    with pytest.raises(ValidationError, match="pool"):
        Settings(database_url=URL, pool=3)  # type: ignore[call-arg]


def test_test_database_url_in_environment_is_not_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TEST_DATABASE_URL belongs to the test harness; extra="forbid" must not trip on it."""
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql+asyncpg://postgres@localhost/x_test")

    settings = Settings()

    assert str(settings.database_url) == URL


def test_validation_error_does_not_reveal_the_database_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The startup error goes to logs; a wrong scheme must not leak the credentials."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:Pr0dPass@db/credits")

    with pytest.raises(ValidationError) as error:
        Settings()

    assert "database_url" in str(error.value)
    assert "Pr0dPass" not in str(error.value)
