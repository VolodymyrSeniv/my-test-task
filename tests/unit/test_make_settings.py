"""make_settings gives tests exactly the values they pass, plus the Settings defaults."""

import pytest

from tests.settings import make_settings

URL = "postgresql+asyncpg://user:secret@localhost:5432/credits_test"


def test_developer_environment_does_not_leak_into_test_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GENERATION_COST", "25")
    monkeypatch.setenv("MAX_TOPUP_AMOUNT", "5")
    monkeypatch.setenv("DB_POOL_SIZE", "3")

    settings = make_settings(URL)

    assert settings.generation_cost == 10
    assert settings.max_topup_amount == 1_000_000_000
    assert settings.db_pool_size == 10


def test_overrides_are_applied() -> None:
    assert make_settings(URL, generation_cost=7).generation_cost == 7
