import asyncio
import json
import logging
from datetime import datetime, timezone

import aio_pika
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import async_session_maker
from app.models.payment import Outbox

logger = logging.getLogger(__name__)

QUEUE_NAME = "payments.new"
EXCHANGE_NAME = "payments.exchange"
ROUTING_KEY = "payments.new"


async def declare_topology(connection: aio_pika.RobustConnection) -> None:
    channel = await connection.channel()
    dlx = await channel.declare_exchange("payments.dlx", aio_pika.ExchangeType.DIRECT, durable=True)
    dlq = await channel.declare_queue("payments.dlq", durable=True)
    await dlq.bind(dlx, routing_key="payments.failed")

    main_exchange = await channel.declare_exchange(EXCHANGE_NAME, aio_pika.ExchangeType.DIRECT, durable=True)
    queue = await channel.declare_queue(
        QUEUE_NAME,
        durable=True,
        arguments={
            "x-dead-letter-exchange": "payments.dlx",
            "x-dead-letter-routing-key": "payments.failed",
        },
    )
    await queue.bind(main_exchange, routing_key=ROUTING_KEY)
    await channel.close()


async def publish_pending_batch(settings: Settings) -> None:
    try:
        connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    except Exception as e:
        logger.warning("outbox: rabbitmq unavailable: %s", e)
        return

    try:
        await declare_topology(connection)
        channel = await connection.channel()
        exchange = await channel.declare_exchange(EXCHANGE_NAME, aio_pika.ExchangeType.DIRECT, durable=True)

        async with async_session_maker() as session:
            await _publish_session(session, exchange)

        await channel.close()
    finally:
        await connection.close()


async def _publish_session(session: AsyncSession, exchange: aio_pika.Exchange) -> None:
    result = await session.execute(
        select(Outbox).where(Outbox.published_at.is_(None)).order_by(Outbox.created_at.asc()).limit(100)
    )
    rows = result.scalars().all()
    now = datetime.now(timezone.utc)
    for row in rows:
        body = json.dumps(row.payload).encode()
        msg = aio_pika.Message(
            body=body,
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            content_type="application/json",
        )
        await exchange.publish(msg, routing_key=ROUTING_KEY)
        row.published_at = now
    await session.commit()


async def outbox_loop(settings: Settings, interval_sec: float = 2.0) -> None:
    while True:
        try:
            await publish_pending_batch(settings)
        except Exception as e:
            logger.exception("outbox publisher error: %s", e)
        await asyncio.sleep(interval_sec)
