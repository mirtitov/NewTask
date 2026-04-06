# Асинхронный сервис процессинга платежей

Микросервис на FastAPI: создание платежа, публикация события в RabbitMQ через outbox, один consumer с эмуляцией шлюза, обновлением статуса в PostgreSQL и отправкой webhook с повторными попытками.

## Запуск (Docker)

```bash
docker compose up --build
```

- API: `http://localhost:8000`
- Документация OpenAPI: `http://localhost:8000/docs`
- RabbitMQ UI: `http://localhost:15672` (guest / guest)

Переменные окружения:

- `DATABASE_URL` — async SQLAlchemy URL (например `postgresql+asyncpg://postgres:postgres@localhost:5432/payments`)
- `RABBITMQ_URL` — `amqp://guest:guest@localhost:5672/`
- `API_KEY` — значение заголовка `X-API-Key`

## Примеры

Создание платежа (новый):

```bash
curl -s -X POST http://localhost:8000/api/v1/payments \
  -H "Content-Type: application/json" \
  -H "X-API-Key: dev-api-key" \
  -H "Idempotency-Key: $(uuidgen)" \
  -d '{
    "amount": "100.50",
    "currency": "RUB",
    "description": "Order 1",
    "metadata": {"order_id": "ord-1"},
    "webhook_url": "https://httpbin.org/post"
  }'
```

Ожидается ответ `202` с `payment_id`, `status`, `created_at`.

Повтор с тем же `Idempotency-Key` возвращает `200` и тот же смысл ответа.

Получение платежа:

```bash
curl -s http://localhost:8000/api/v1/payments/<payment_id> \
  -H "X-API-Key: dev-api-key"
```

## Локальный запуск без Docker

Нужны PostgreSQL и RabbitMQ. Установите зависимости, задайте `.env`, выполните миграции и поднимите API и consumer в отдельных процессах:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/payments
export RABBITMQ_URL=amqp://guest:guest@localhost:5672/
export API_KEY=dev-api-key
alembic upgrade head
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Во втором терминале:

```bash
faststream run consumer.main:app
```

## Поведение

- Заголовок `Idempotency-Key` обязателен при создании платежа.
- Все запросы к API требуют `X-API-Key`.
- Событие `payments.new` публикуется в RabbitMQ после записи в таблицу `outbox` и последующей доставки фоновым publisher.
- Consumer эмулирует шлюз (2–5 с, ~90% успех), выставляет статус `succeeded` или `failed`, затем вызывает webhook; при ошибках webhook — до трёх попыток с задержками 1 с, 2 с, 4 с; при неудаче обработки сообщения — до трёх попыток на уровне очереди, затем сообщение попадает в DLQ `payments.dlq`.
