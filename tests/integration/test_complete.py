"""POST /generations/{id}/complete (US3, contracts/http-api.md)."""

import asyncio
import uuid
from collections import Counter
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app import services
from app.domain import CompleteDecision
from app.main import create_app
from tests.settings import make_settings

pytestmark = pytest.mark.integration

ALICE = uuid.UUID("a11ce000-0000-4000-8000-000000000001")


async def _rows(engine: AsyncEngine, sql: str) -> list[tuple[Any, ...]]:
    async with engine.connect() as conn:
        return [tuple(row) for row in (await conn.execute(text(sql))).all()]


async def _pending_generation(client: httpx.AsyncClient, credits: int = 25) -> uuid.UUID:
    """A topped-up ALICE with one pending generation (10 credits charged)."""
    topup = await client.post(
        "/topup", json={"user_id": str(ALICE), "payment_id": "pay-1", "amount": credits}
    )
    assert topup.status_code == 200
    started = await client.post("/generations", json={"user_id": str(ALICE)})
    assert started.status_code == 201
    return uuid.UUID(started.json()["id"])


async def test_complete_with_ok_true_marks_generation_done(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    generation_id = await _pending_generation(client)

    response = await client.post(f"/generations/{generation_id}/complete", json={"ok": True})

    assert response.status_code == 200
    assert response.json() == {"id": str(generation_id), "user_id": str(ALICE), "status": "done"}
    assert await _rows(engine, "SELECT status FROM generations") == [("done",)]
    assert await _rows(engine, "SELECT balance FROM users") == [(15,)]
    assert await _rows(engine, "SELECT type FROM ledger ORDER BY id") == [("topup",), ("charge",)]


async def test_status_change_updates_updated_at(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    generation_id = await _pending_generation(client)

    await client.post(f"/generations/{generation_id}/complete", json={"ok": True})

    assert await _rows(engine, "SELECT updated_at > created_at FROM generations") == [(True,)]


async def test_complete_with_ok_false_fails_generation_and_refunds_credits(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    generation_id = await _pending_generation(client)

    response = await client.post(f"/generations/{generation_id}/complete", json={"ok": False})

    assert response.status_code == 200
    assert response.json() == {
        "id": str(generation_id),
        "user_id": str(ALICE),
        "status": "failed",
    }
    assert await _rows(engine, "SELECT status FROM generations") == [("failed",)]
    assert await _rows(engine, "SELECT balance FROM users") == [(25,)]
    assert await _rows(
        engine, "SELECT user_id, amount, generation_id FROM ledger WHERE type = 'refund'"
    ) == [(ALICE, 10, generation_id)]


async def test_refund_equals_the_charge_even_if_the_cost_changed(
    migrated_database: str, engine: AsyncEngine
) -> None:
    """The refund is the generation's own charge, not the current GENERATION_COST."""
    before = create_app(make_settings(migrated_database, db_pool_size=2, generation_cost=10))
    after = create_app(make_settings(migrated_database, db_pool_size=2, generation_cost=25))
    async with (
        httpx.AsyncClient(transport=httpx.ASGITransport(app=before), base_url="http://t") as old,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=after), base_url="http://t") as new,
    ):
        generation_id = await _pending_generation(old, credits=25)
        response = await new.post(f"/generations/{generation_id}/complete", json={"ok": False})
    await before.state.engine.dispose()
    await after.state.engine.dispose()

    assert response.status_code == 200
    assert await _rows(engine, "SELECT balance FROM users") == [(25,)]
    assert await _rows(engine, "SELECT amount FROM ledger WHERE type = 'refund'") == [(10,)]


@pytest.mark.parametrize(("ok", "status"), [(True, "done"), (False, "failed")])
async def test_repeated_complete_with_same_result_is_a_noop(
    client: httpx.AsyncClient, engine: AsyncEngine, ok: bool, status: str
) -> None:
    generation_id = await _pending_generation(client)
    await client.post(f"/generations/{generation_id}/complete", json={"ok": ok})
    balance = await _rows(engine, "SELECT balance FROM users")
    ledger = await _rows(engine, "SELECT id, type, amount FROM ledger ORDER BY id")
    updated_at = await _rows(engine, "SELECT updated_at FROM generations")

    response = await client.post(f"/generations/{generation_id}/complete", json={"ok": ok})

    assert response.status_code == 200
    assert response.json() == {"id": str(generation_id), "user_id": str(ALICE), "status": status}
    assert await _rows(engine, "SELECT balance FROM users") == balance
    assert await _rows(engine, "SELECT id, type, amount FROM ledger ORDER BY id") == ledger
    assert await _rows(engine, "SELECT updated_at FROM generations") == updated_at


async def test_concurrent_failures_refund_exactly_once(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    """SC-003: 20 simultaneous ok=false for one generation -> one refund."""
    generation_id = await _pending_generation(client)

    responses = await asyncio.gather(
        *(
            client.post(f"/generations/{generation_id}/complete", json={"ok": False})
            for _ in range(20)
        )
    )

    assert Counter(r.status_code for r in responses) == {200: 20}
    assert {r.json()["status"] for r in responses} == {"failed"}
    assert await _rows(engine, "SELECT balance FROM users") == [(25,)]
    assert await _rows(engine, "SELECT count(*) FROM ledger WHERE type = 'refund'") == [(1,)]


@pytest.mark.parametrize(("first", "second"), [(True, False), (False, True)])
async def test_conflicting_complete_returns_409_and_changes_nothing(
    client: httpx.AsyncClient, engine: AsyncEngine, first: bool, second: bool
) -> None:
    generation_id = await _pending_generation(client)
    await client.post(f"/generations/{generation_id}/complete", json={"ok": first})
    state = await _rows(engine, "SELECT status, updated_at FROM generations")
    balance = await _rows(engine, "SELECT balance FROM users")
    ledger = await _rows(engine, "SELECT id, type, amount FROM ledger ORDER BY id")

    response = await client.post(f"/generations/{generation_id}/complete", json={"ok": second})

    assert response.status_code == 409
    assert response.json()["code"] == "generation_conflict"
    assert await _rows(engine, "SELECT status, updated_at FROM generations") == state
    assert await _rows(engine, "SELECT balance FROM users") == balance
    assert await _rows(engine, "SELECT id, type, amount FROM ledger ORDER BY id") == ledger


async def test_concurrent_contradicting_results_apply_exactly_one(
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    """FR-014: ok=true and ok=false at once -> one 200, one 409; refund only if ok=false won."""
    topup = await client.post(
        "/topup", json={"user_id": str(ALICE), "payment_id": "pay-1", "amount": 100}
    )
    assert topup.status_code == 200
    generation_ids = []
    for _ in range(10):
        started = await client.post("/generations", json={"user_id": str(ALICE)})
        generation_ids.append(uuid.UUID(started.json()["id"]))

    pairs = await asyncio.gather(
        *(
            asyncio.gather(
                client.post(f"/generations/{generation_id}/complete", json={"ok": True}),
                client.post(f"/generations/{generation_id}/complete", json={"ok": False}),
            )
            for generation_id in generation_ids
        )
    )

    for done, failed in pairs:
        assert sorted([done.status_code, failed.status_code]) == [200, 409]
    statuses = dict(await _rows(engine, "SELECT id, status FROM generations"))
    refunds = await _rows(engine, "SELECT generation_id FROM ledger WHERE type = 'refund'")
    refunded = {generation_id for (generation_id,) in refunds}
    assert refunded == {gid for gid, status in statuses.items() if status == "failed"}
    assert await _rows(engine, "SELECT balance FROM users") == [(10 * len(refunded),)]


@pytest.mark.parametrize("ok", [True, False])
async def test_complete_for_unknown_generation_returns_404(
    client: httpx.AsyncClient, engine: AsyncEngine, ok: bool
) -> None:
    response = await client.post(f"/generations/{uuid.uuid4()}/complete", json={"ok": ok})

    assert response.status_code == 404
    assert response.json()["code"] == "generation_not_found"
    for table in ("users", "generations", "ledger"):
        assert await _rows(engine, f"SELECT * FROM {table}") == []


async def test_apply_decision_without_a_transition_is_an_error(
    migrated_database: str, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """research.md R6: "apply" after the conditional UPDATE found nothing means a broken state.

    It must fail (500, rolled back), not answer 200 as if it were a harmless repeat.
    """
    app = create_app(make_settings(migrated_database, db_pool_size=2))
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        generation_id = await _pending_generation(client)
        await client.post(f"/generations/{generation_id}/complete", json={"ok": True})
        monkeypatch.setattr(services, "decide_complete", lambda status, ok: CompleteDecision.APPLY)
        response = await client.post(f"/generations/{generation_id}/complete", json={"ok": True})
    await app.state.engine.dispose()

    assert response.status_code == 500
    assert await _rows(engine, "SELECT status FROM generations") == [("done",)]


@pytest.mark.parametrize(
    ("path_id", "body"),
    [
        pytest.param("not-a-uuid", {"ok": True}, id="id-not-uuid"),
        pytest.param(str(uuid.uuid4()), {"ok": "true"}, id="ok-string"),
        pytest.param(str(uuid.uuid4()), {}, id="ok-missing"),
    ],
)
async def test_invalid_complete_request_returns_422(
    client: httpx.AsyncClient, path_id: str, body: dict[str, Any]
) -> None:
    response = await client.post(f"/generations/{path_id}/complete", json=body)

    assert response.status_code == 422
