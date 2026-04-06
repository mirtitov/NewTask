import asyncio
import json
import logging
import random
import uuid
from datetime import datetime, timezone

import aio_pika
import httpx
from faststream import FastStream
from faststream.rabbit import RabbitBroker, RabbitQueue
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings
from app.models.payment import Payment, PaymentStatus

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

QUEUE_NAME = "payments.new"
EXCHANGE_NAME = "payments.exchange"
ROUTING_KEY = "payments.new"
DLX_NAME = "payments.dlx"
DLQ_NAME = "payments.dlq"
DLQ_ROUTING_KEY = "payments.failed"

settings = get_settings()
engine = create_async_engine(settings.database_url, echo=False)
session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

broker = RabbitBroker(settings.rabbitmq_url)


async def declare_topology() -> None:
    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    try:
        channel = await connection.channel()
        dlx = await channel.declare_exchange(DLX_NAME, aio_pika.ExchangeType.DIRECT, durable=True)
        dlq = await channel.declare_queue(DLQ_NAME, durable=True)
        await dlq.bind(dlx, routing_key=DLQ_ROUTING_KEY)
        main_exchange = await channel.declare_exchange(EXCHANGE_NAME, aio_pika.ExchangeType.DIRECT, durable=True)
        queue = await channel.declare_queue(
            QUEUE_NAME,
            durable=True,
            arguments={
                "x-dead-letter-exchange": DLX_NAME,
                "x-dead-letter-routing-key": DLQ_ROUTING_KEY,
            },
        )
        await queue.bind(main_exchange, routing_key=ROUTING_KEY)
        await channel.close()
    finally:
        await connection.close()


async def send_webhook(url: str, payload: dict) -> None:
    delays = [1.0, 2.0, 4.0]
    last_exc: Exception | None = None
    async with httpx.AsyncClient(timeout=30.0) as client:
        for attempt in range(3):
            try:
                response = await client.post(url, json=payload)
                if response.is_success:
                    return
                last_exc = RuntimeError(f"webhook status {response.status_code}")
            except Exception as e:
                last_exc = e
            if attempt < 2:
                await asyncio.sleep(delays[attempt])
    raise RuntimeError("webhook failed after retries") from last_exc


async def publish_retry(payload: dict) -> None:
    new_payload = dict(payload)
    new_payload["retry_count"] = int(payload.get("retry_count", 0)) + 1
    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    try:
        channel = await connection.channel()
        exchange = await channel.declare_exchange(EXCHANGE_NAME, aio_pika.ExchangeType.DIRECT, durable=True)
        body = json.dumps(new_payload).encode()
        msg = aio_pika.Message(
            body=body,
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            content_type="application/json",
        )
        await exchange.publish(msg, routing_key=ROUTING_KEY)
        await channel.close()
    finally:
        await connection.close()


async def publish_dlq(payload: dict) -> None:
    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    try:
        channel = await connection.channel()
        dlx = await channel.declare_exchange(DLX_NAME, aio_pika.ExchangeType.DIRECT, durable=True)
        body = json.dumps(payload).encode()
        msg = aio_pika.Message(
            body=body,
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            content_type="application/json",
        )
        await dlx.publish(msg, routing_key=DLQ_ROUTING_KEY)
        await channel.close()
    finally:
        await connection.close()


async def process_payload(payload: dict) -> None:
    payment_id = uuid.UUID(payload["payment_id"])
    retry_count = int(payload.get("retry_count", 0))

    try:
        async with session_factory() as session:
            result = await session.execute(select(Payment).where(Payment.id == payment_id))
            payment = result.scalar_one_or_none()
            if not payment:
                return

            if payment.processed_at is None:
                delay = random.uniform(2.0, 5.0)
                await asyncio.sleep(delay)
                gateway_ok = random.random() < 0.9
                new_status = PaymentStatus.succeeded if gateway_ok else PaymentStatus.failed
                payment.status = new_status
                payment.processed_at = datetime.now(timezone.utc)
                await session.commit()
                await session.refresh(payment)

            webhook_body = {
                "payment_id": str(payment.id),
                "status": payment.status.value,
                "amount": str(payment.amount),
                "currency": payment.currency.value,
                "description": payment.description,
                "metadata": payment.metadata_,
            }
            await send_webhook(payment.webhook_url, webhook_body)
    except Exception:
        logger.exception("payment processing failed")
        if retry_count >= 2:
            await publish_dlq(payload)
        else:
            await publish_retry(payload)


@broker.subscriber(
    RabbitQueue(
        QUEUE_NAME,
        durable=True,
        arguments={
            "x-dead-letter-exchange": DLX_NAME,
            "x-dead-letter-routing-key": DLQ_ROUTING_KEY,
        },
    )
)
async def on_payment_message(message: dict) -> None:
    await process_payload(message)


app = FastStream(broker, after_startup=[declare_topology])
