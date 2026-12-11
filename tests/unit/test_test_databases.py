import pytest
from sqlalchemy import make_url

from tests.integration.databases import alembic_config, is_test_database, worker_database_url

BASE = "postgresql+asyncpg://postgres:secret@localhost:5433/credits_test"


def test_worker_gets_database_with_worker_suffix() -> None:
    url = make_url(worker_database_url(BASE, "gw0"))

    assert url.database == "credits_test_gw0"
    assert (url.drivername, url.username, url.password, url.host, url.port) == (
        "postgresql+asyncpg",
        "postgres",
        "secret",
        "localhost",
        5433,
    )


def test_without_xdist_the_base_database_is_used() -> None:
    assert worker_database_url(BASE, "master") == BASE


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        pytest.param(BASE, True, id="test-database"),
        pytest.param(BASE.replace("credits_test", "credits"), False, id="real-database"),
        pytest.param(BASE.replace("credits_test", "credits_test_prod"), False, id="test-inside"),
    ],
)
def test_only_databases_named_test_are_accepted(url: str, expected: bool) -> None:
    assert is_test_database(url) is expected


def test_alembic_config_keeps_percent_encoded_url_intact() -> None:
    # ConfigParser interpolation would choke on '%': a password with '@' is '%40' in a URL.
    url = "postgresql+asyncpg://postgres:p%40ss@localhost:5433/credits_test_gw0"

    assert alembic_config(url).get_main_option("sqlalchemy.url") == url
