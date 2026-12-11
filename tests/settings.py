"""Settings for tests: given explicitly, never read from the developer's .env."""

from typing import Any

from app.settings import Settings


def make_settings(database_url: str, **overrides: Any) -> Settings:
    return Settings(database_url=database_url, _env_file=None, **overrides)
