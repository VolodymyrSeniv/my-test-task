"""HTTP endpoints: validate input, call a service, shape the response."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.exceptions import RequestValidationError

from app import services
from app.db import Session
from app.schemas import (
    BalanceResponse,
    CompleteRequest,
    CompleteResponse,
    ErrorResponse,
    GenerationRequest,
    GenerationResponse,
    Operation,
    TopupRequest,
    TopupResponse,
)
from app.settings import Settings

router = APIRouter()


def get_settings(request: Request) -> Settings:
    """The Settings create_app was built with (constitution XIV)."""
    settings: Settings = request.app.state.settings
    return settings


AppSettings = Annotated[Settings, Depends(get_settings)]


def limited_topup(body: TopupRequest, settings: AppSettings) -> TopupRequest:
    """Reject an amount above Settings.max_topup_amount with FastAPI's standard 422.

    The schema is defined once at import and cannot know the settings, so the bound is
    checked here, before the request transaction starts.
    """
    limit = settings.max_topup_amount
    if body.amount > limit:
        raise RequestValidationError(
            [
                {
                    "type": "less_than_equal",
                    "loc": ("body", "amount"),
                    "msg": f"Input should be less than or equal to {limit}",
                    "input": body.amount,
                    "ctx": {"le": limit},
                }
            ]
        )
    return body


@router.post("/topup", responses={409: {"model": ErrorResponse}})
async def post_topup(
    body: Annotated[TopupRequest, Depends(limited_topup)], session: Session
) -> TopupResponse:
    result = await services.topup(session, body.user_id, body.payment_id, body.amount)
    return TopupResponse(
        user_id=body.user_id,
        payment_id=body.payment_id,
        credited=result.credited,
        balance=result.balance,
    )


@router.post("/generations", status_code=201, responses={402: {"model": ErrorResponse}})
async def post_generation(
    body: GenerationRequest, session: Session, settings: AppSettings
) -> GenerationResponse:
    result = await services.start_generation(session, body.user_id, settings.generation_cost)
    return GenerationResponse(
        id=result.id, user_id=result.user_id, status=result.status, balance=result.balance
    )


@router.post(
    "/generations/{generation_id}/complete",
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
async def post_complete(
    generation_id: uuid.UUID, body: CompleteRequest, session: Session
) -> CompleteResponse:
    result = await services.complete_generation(session, generation_id, body.ok)
    return CompleteResponse(id=result.id, user_id=result.user_id, status=result.status)


@router.get("/balance")
async def get_balance(user_id: uuid.UUID, session: Session) -> BalanceResponse:
    # Read-only: an unknown user gets 0 and [] and is not created (FR-017).
    result = await services.get_balance(session, user_id)
    return BalanceResponse(
        user_id=user_id,
        balance=result.balance,
        operations=[
            Operation(
                id=op.id,
                type=op.type,
                amount=op.amount,
                payment_id=op.payment_id,
                generation_id=op.generation_id,
                created_at=op.created_at,
            )
            for op in result.operations
        ],
    )
