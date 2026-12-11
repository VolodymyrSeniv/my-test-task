"""Settings from environment variables, read when the app is created."""

import os


def database_url() -> str:
    try:
        return os.environ["DATABASE_URL"]
    except KeyError:
        raise RuntimeError(
            "DATABASE_URL is not set (e.g. postgresql+asyncpg://user:pass@host:5432/db)"
        ) from None


def db_pool_size() -> int:
    return int(os.environ.get("DB_POOL_SIZE", "10"))
