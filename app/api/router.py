import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_idempotency_key, verify_api_key
from app.db import get_session
from app.schemas.payment import PaymentCreate, PaymentCreateResponse, PaymentDetail
from app.services import payment_service

router = APIRouter(prefix="/api/v1/payments", tags=["payments"])


@router.post(
    "",
    dependencies=[Depends(verify_api_key)],
)
async def create_payment(
    body: PaymentCreate,
    session: Annotated[AsyncSession, Depends(get_session)],
    idempotency_key: Annotated[str, Depends(require_idempotency_key)],
) -> JSONResponse:
    payment, created = await payment_service.create_payment(session, body, idempotency_key)
    await session.commit()
    payload = PaymentCreateResponse(
        payment_id=payment.id,
        status=payment.status.value,
        created_at=payment.created_at,
    )
    data = payload.model_dump(mode="json")
    if not created:
        return JSONResponse(content=data, status_code=status.HTTP_200_OK)
    return JSONResponse(content=data, status_code=status.HTTP_202_ACCEPTED)


@router.get(
    "/{payment_id}",
    response_model=PaymentDetail,
    dependencies=[Depends(verify_api_key)],
)
async def get_payment(
    payment_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PaymentDetail:
    payment = await payment_service.get_payment_by_id(session, payment_id)
    if not payment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment not found")
    return PaymentDetail.model_validate(payment)
