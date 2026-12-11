"""Settings for tests: only the values a test passes plus the defaults.

Neither the developer's .env nor exported variables (say GENERATION_COST=25 left over from
trying the app) may change what a test sees.
"""

from typing import Any

from pydantic_settings import BaseSettings, PydanticBaseSettingsSource

from app.settings import Settings


class _ExplicitSettings(Settings):
    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings,)


def make_settings(database_url: str, **overrides: Any) -> Settings:
    return _ExplicitSettings(database_url=database_url, **overrides)
