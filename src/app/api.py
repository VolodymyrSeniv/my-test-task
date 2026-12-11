"""HTTP endpoints: validate input, call a service, shape the response."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app import services
from app.db import Session
from app.schemas import (
    ErrorResponse,
    GenerationRequest,
    GenerationResponse,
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


@router.post("/topup", responses={409: {"model": ErrorResponse}})
async def post_topup(body: TopupRequest, session: Session) -> TopupResponse:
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
