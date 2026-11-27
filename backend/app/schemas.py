"""Validated request schemas for the commerce storefront and analytics tracking."""
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, field_validator

ALLOWED_EVENTS = {
    "page_view", "view_category", "view_product", "search", "sign_up", "login",
    "add_to_cart", "remove_from_cart", "begin_checkout", "purchase", "refund",
}


class EventIn(BaseModel):
    event_id: UUID = Field(default_factory=uuid4)
    anonymous_id: UUID
    session_id: UUID
    event_name: str
    ts: datetime | None = None
    properties: dict[str, Any] = Field(default_factory=dict)
    device: str | None = Field(None, max_length=32)
    source: str | None = Field(None, max_length=128)

    @field_validator("event_name")
    @classmethod
    def validate_event_name(cls, value: str) -> str:
        if value not in ALLOWED_EVENTS:
            raise ValueError(f"event_name phải thuộc {sorted(ALLOWED_EVENTS)}")
        return value

    @field_validator("ts")
    @classmethod
    def validate_timestamp(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return value
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        if value > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise ValueError("ts không được ở tương lai")
        return value


class CustomerRegister(BaseModel):
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=2, max_length=120)
    phone: str | None = Field(None, max_length=32)


class CustomerLogin(BaseModel):
    email: str
    password: str


class ProductWrite(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    category_id: int | None = None
    description: str = Field(default="", max_length=10000)
    price: float = Field(ge=0)
    stock: int = Field(ge=0)
    image_url: str | None = Field(None, max_length=1000)
    active: bool = True
    brand_id: int | None = Field(None, ge=1)
    original_price: float | None = Field(None, ge=0)
    short_description: str = Field(default="", max_length=500)
    specs: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list, max_length=30)
    sold_count: int | None = Field(None, ge=0)
    rating_avg: float | None = Field(None, ge=0, le=5)
    rating_count: int | None = Field(None, ge=0)
    images: list[str] | None = Field(None, max_length=12)
    is_featured: bool = False
    sale_ends_at: datetime | None = None


class OrderStatusUpdate(BaseModel):
    status: str
    payment_status: str | None = None
