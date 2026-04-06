import uuid
from datetime import datetime
from decimal import Decimal
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


class CurrencySchema(str, Enum):
    RUB = "RUB"
    USD = "USD"
    EUR = "EUR"


class PaymentStatusSchema(str, Enum):
    pending = "pending"
    succeeded = "succeeded"
    failed = "failed"


class PaymentCreate(BaseModel):
    amount: Decimal = Field(gt=0)
    currency: CurrencySchema
    description: str
    metadata: dict = Field(default_factory=dict)
    webhook_url: HttpUrl


class PaymentCreateResponse(BaseModel):
    payment_id: uuid.UUID
    status: str
    created_at: datetime


class PaymentDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True, use_enum_values=True)

    id: uuid.UUID
    amount: Decimal
    currency: CurrencySchema
    description: str
    metadata: dict = Field(validation_alias="metadata_")
    status: PaymentStatusSchema
    idempotency_key: str
    webhook_url: str
    created_at: datetime
    processed_at: datetime | None
