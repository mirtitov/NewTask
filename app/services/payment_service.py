import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payment import Currency, Outbox, Payment, PaymentStatus
from app.schemas.payment import PaymentCreate


async def get_payment_by_id(session: AsyncSession, payment_id: uuid.UUID) -> Payment | None:
    result = await session.execute(select(Payment).where(Payment.id == payment_id))
    return result.scalar_one_or_none()


async def get_payment_by_idempotency_key(session: AsyncSession, key: str) -> Payment | None:
    result = await session.execute(select(Payment).where(Payment.idempotency_key == key))
    return result.scalar_one_or_none()


async def create_payment(
    session: AsyncSession,
    body: PaymentCreate,
    idempotency_key: str,
) -> tuple[Payment, bool]:
    existing = await get_payment_by_idempotency_key(session, idempotency_key)
    if existing:
        return existing, False

    payment = Payment(
        amount=body.amount,
        currency=Currency(body.currency.value),
        description=body.description,
        metadata_=body.metadata,
        status=PaymentStatus.pending,
        idempotency_key=idempotency_key,
        webhook_url=str(body.webhook_url),
    )
    session.add(payment)
    await session.flush()

    outbox = Outbox(
        payment_id=payment.id,
        payload={
            "event": "payments.new",
            "payment_id": str(payment.id),
            "retry_count": 0,
        },
    )
    session.add(outbox)
    await session.flush()
    return payment, True
