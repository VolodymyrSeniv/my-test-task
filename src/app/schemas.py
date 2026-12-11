"""HTTP request and response bodies (contracts/http-api.md).

Strict types on purpose: in lax mode Pydantic turns "10" and 10.0 into 10, while the
contract requires 422 for strings and fractional amounts.
"""

from typing import Annotated

from pydantic import BaseModel, Field, StrictInt, StrictStr

MAX_TOPUP_AMOUNT = 1_000_000_000

# PostgreSQL text cannot store NUL; rejecting it here keeps such input a 422, not a 500.
_NO_NUL = r"^[^\x00]*$"

UserId = Annotated[StrictStr, Field(min_length=1, max_length=64, pattern=_NO_NUL)]
PaymentId = Annotated[StrictStr, Field(min_length=1, max_length=128, pattern=_NO_NUL)]


class TopupRequest(BaseModel):
    user_id: UserId
    payment_id: PaymentId
    amount: Annotated[StrictInt, Field(gt=0, le=MAX_TOPUP_AMOUNT)]


class TopupResponse(BaseModel):
    user_id: str
    payment_id: str
    credited: bool
    balance: int
