"""Business events (NFR-003, SC-007): one record each, with request_id and the entity ids.

Every event is checked for its name, level and the fields from the NFR-003 table; the
record's request_id must be the X-Request-ID of the request that caused it.

Levels: an applied operation or a harmless replay -> info; a rejected request -> the level
of its HTTP mapping in app.errors (402 info, 409 warning).
"""

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

pytestmark = pytest.mark.integration

ALICE = uuid.UUID("a11ce000-0000-4000-8000-000000000001")
BOB = uuid.UUID("b0b00000-0000-4000-8000-000000000002")


@dataclass(frozen=True)
class Expected:
    response: httpx.Response
    event: str
    level: int
    fields: dict[str, Any]


Scenario = Callable[[httpx.AsyncClient], Awaitable[Expected]]


@pytest.fixture(autouse=True)
def info_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)


async def _topup(
    client: httpx.AsyncClient,
    user_id: uuid.UUID = ALICE,
    payment_id: str = "pay-1",
    amount: int = 25,
) -> httpx.Response:
    return await client.post(
        "/topup", json={"user_id": str(user_id), "payment_id": payment_id, "amount": amount}
    )


async def _start(client: httpx.AsyncClient) -> uuid.UUID:
    response = await client.post("/generations", json={"user_id": str(ALICE)})
    assert response.status_code == 201
    return uuid.UUID(response.json()["id"])


async def _complete(
    client: httpx.AsyncClient, generation_id: uuid.UUID, ok: bool
) -> httpx.Response:
    return await client.post(f"/generations/{generation_id}/complete", json={"ok": ok})


async def topup_credited(client: httpx.AsyncClient) -> Expected:
    response = await _topup(client)
    fields = {"user_id": ALICE, "payment_id": "pay-1", "amount": 25, "balance": 25}
    return Expected(response, "topup.credited", logging.INFO, fields)


async def topup_duplicate(client: httpx.AsyncClient) -> Expected:
    await _topup(client)
    response = await _topup(client)
    fields = {"user_id": ALICE, "payment_id": "pay-1"}
    return Expected(response, "topup.duplicate", logging.INFO, fields)


async def topup_conflict(client: httpx.AsyncClient) -> Expected:
    await _topup(client)
    response = await _topup(client, user_id=BOB)
    fields = {"user_id": BOB, "payment_id": "pay-1"}
    return Expected(response, "topup.conflict", logging.WARNING, fields)


async def generation_charged(client: httpx.AsyncClient) -> Expected:
    await _topup(client)
    response = await client.post("/generations", json={"user_id": str(ALICE)})
    generation_id = uuid.UUID(response.json()["id"])
    fields = {"user_id": ALICE, "generation_id": generation_id, "amount": 10, "balance": 15}
    return Expected(response, "generation.charged", logging.INFO, fields)


async def generation_insufficient_credits(client: httpx.AsyncClient) -> Expected:
    await _topup(client, amount=9)
    response = await client.post("/generations", json={"user_id": str(ALICE)})
    fields = {"user_id": ALICE, "required": 10}
    return Expected(response, "generation.insufficient_credits", logging.INFO, fields)


async def generation_done(client: httpx.AsyncClient) -> Expected:
    await _topup(client)
    generation_id = await _start(client)
    response = await _complete(client, generation_id, ok=True)
    fields = {"user_id": ALICE, "generation_id": generation_id}
    return Expected(response, "generation.done", logging.INFO, fields)


async def generation_failed(client: httpx.AsyncClient) -> Expected:
    await _topup(client)
    generation_id = await _start(client)
    response = await _complete(client, generation_id, ok=False)
    fields = {"user_id": ALICE, "generation_id": generation_id}
    return Expected(response, "generation.failed", logging.INFO, fields)


async def credits_refunded(client: httpx.AsyncClient) -> Expected:
    await _topup(client)
    generation_id = await _start(client)
    response = await _complete(client, generation_id, ok=False)
    fields = {"user_id": ALICE, "generation_id": generation_id, "amount": 10, "balance": 25}
    return Expected(response, "credits.refunded", logging.INFO, fields)


async def generation_complete_noop(client: httpx.AsyncClient) -> Expected:
    await _topup(client)
    generation_id = await _start(client)
    await _complete(client, generation_id, ok=True)
    response = await _complete(client, generation_id, ok=True)
    fields = {"generation_id": generation_id, "status": "done"}
    return Expected(response, "generation.complete_noop", logging.INFO, fields)


async def generation_complete_conflict(client: httpx.AsyncClient) -> Expected:
    await _topup(client)
    generation_id = await _start(client)
    await _complete(client, generation_id, ok=True)
    response = await _complete(client, generation_id, ok=False)
    fields = {"generation_id": generation_id, "status": "done", "ok": False}
    return Expected(response, "generation.complete_conflict", logging.WARNING, fields)


EVENTS = [
    topup_credited,
    topup_duplicate,
    topup_conflict,
    generation_charged,
    generation_insufficient_credits,
    generation_done,
    generation_failed,
    credits_refunded,
    generation_complete_noop,
    generation_complete_conflict,
]


def _request_records(caplog: pytest.LogCaptureFixture, request_id: str) -> list[logging.LogRecord]:
    return [
        r
        for r in caplog.records
        if r.name.startswith("app") and r.__dict__.get("request_id") == request_id
    ]


@pytest.mark.parametrize("scenario", [pytest.param(s, id=s.__name__) for s in EVENTS])
async def test_business_event_is_logged_once_with_its_ids(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture, scenario: Scenario
) -> None:
    expected = await scenario(client)
    request_id = expected.response.headers["X-Request-ID"]

    records = [r for r in _request_records(caplog, request_id) if r.getMessage() == expected.event]

    assert len(records) == 1, f"{expected.event} logged {len(records)} times"
    [record] = records
    assert record.name == "app.services"
    assert record.levelno == expected.level
    assert record.exc_info is None
    for field, value in expected.fields.items():
        assert record.__dict__.get(field) == value, field


async def test_every_record_of_a_request_carries_its_request_id(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    """SC-007: a failed generation logs several records; all share the request's id."""
    await _topup(client)
    generation_id = await _start(client)
    caplog.clear()

    response = await client.post(
        f"/generations/{generation_id}/complete",
        json={"ok": False},
        headers={"X-Request-ID": "req-sc-007"},
    )

    assert response.headers["X-Request-ID"] == "req-sc-007"
    records = [r for r in caplog.records if r.name.startswith("app")]
    assert [r.getMessage() for r in records] == [
        "generation.failed",
        "credits.refunded",
        "request.finished",
    ]
    assert {r.__dict__["request_id"] for r in records} == {"req-sc-007"}
