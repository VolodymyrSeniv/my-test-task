"""HTTP endpoints: validate input, call a service, shape the response."""

from fastapi import APIRouter

from app import services
from app.db import Session
from app.schemas import (
    ErrorResponse,
    GenerationRequest,
    GenerationResponse,
    TopupRequest,
    TopupResponse,
)

router = APIRouter()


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
async def post_generation(body: GenerationRequest, session: Session) -> GenerationResponse:
    result = await services.start_generation(session, body.user_id)
    return GenerationResponse(
        id=result.id, user_id=result.user_id, status=result.status, balance=result.balance
    )
