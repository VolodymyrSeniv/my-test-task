"""The generated OpenAPI schema documents the domain error responses (contracts/http-api.md)."""

from typing import Any

import pytest

from app.main import create_app
from tests.settings import make_settings

URL = "postgresql+asyncpg://user:secret@localhost:5432/credits_test"


@pytest.fixture(scope="module")
def schema() -> dict[str, Any]:
    openapi: dict[str, Any] = create_app(make_settings(URL, db_pool_size=1)).openapi()
    return openapi


@pytest.mark.parametrize(
    ("path", "status"),
    [
        pytest.param("/topup", "409", id="topup-payment-conflict"),
        pytest.param("/generations", "402", id="generation-insufficient-credits"),
        pytest.param("/generations/{generation_id}/complete", "404", id="complete-not-found"),
        pytest.param("/generations/{generation_id}/complete", "409", id="complete-conflict"),
    ],
)
def test_domain_error_response_is_documented(
    schema: dict[str, Any], path: str, status: str
) -> None:
    responses = schema["paths"][path]["post"]["responses"]

    assert status in responses
    body = responses[status]["content"]["application/json"]["schema"]
    assert body == {"$ref": "#/components/schemas/ErrorResponse"}
    assert set(schema["components"]["schemas"]["ErrorResponse"]["required"]) == {
        "detail",
        "code",
    }


def test_balance_documents_the_validation_error(schema: dict[str, Any]) -> None:
    responses = schema["paths"]["/balance"]["get"]["responses"]

    assert set(responses) == {"200", "422"}
    body = responses["422"]["content"]["application/json"]["schema"]
    assert body == {"$ref": "#/components/schemas/HTTPValidationError"}
