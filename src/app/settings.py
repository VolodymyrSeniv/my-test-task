"""Application configuration: the only place it is defined (constitution XIV, research.md R10).

Create one Settings at process start (create_app, migrations/env.py, the seed) and pass it
on; nothing else reads the environment.
"""

from typing import Annotated, Literal

from pydantic import Field, PositiveInt, PostgresDsn, UrlConstraints
from pydantic_settings import BaseSettings, SettingsConfigDict

# The app uses an async engine, so only the asyncpg driver works.
AsyncpgDsn = Annotated[PostgresDsn, UrlConstraints(allowed_schemes=["postgresql+asyncpg"])]

# One operation moves at most 1e9 credits, so a balance cannot overflow BIGINT in practice
# (spec Assumptions). A validation bound, not a configuration value.
Credits = Annotated[PositiveInt, Field(le=1_000_000_000)]


class Settings(BaseSettings):
    # Priority: constructor arguments, then environment variables, then .env.
    # extra="forbid" rejects unknown .env keys and arguments; unrelated environment
    # variables (PATH, TEST_DATABASE_URL) are not read at all.
    # hide_input_in_errors: the startup error must not print DATABASE_URL with its password.
    model_config = SettingsConfigDict(env_file=".env", extra="forbid", hide_input_in_errors=True)

    database_url: AsyncpgDsn
    db_pool_size: PositiveInt = 10
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    generation_cost: Credits = 10
    max_topup_amount: Credits = 1_000_000_000
