"""HTTP endpoints: validate input, call a service, shape the response."""

from fastapi import APIRouter

from app import services
from app.db import Session
from app.schemas import TopupRequest, TopupResponse

router = APIRouter()


@router.post("/topup")
async def post_topup(body: TopupRequest, session: Session) -> TopupResponse:
    result = await services.topup(session, body.user_id, body.payment_id, body.amount)
    return TopupResponse(
        user_id=body.user_id,
        payment_id=body.payment_id,
        credited=result.credited,
        balance=result.balance,
    )
