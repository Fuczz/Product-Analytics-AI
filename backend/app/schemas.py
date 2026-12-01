"""Validated request schemas for the commerce storefront and analytics tracking."""
from datetime import datetime, timedelta, timezone
from math import isfinite
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, field_validator, model_validator
from urllib.parse import urlsplit

ALLOWED_EVENTS = {
    "page_view", "view_category", "view_product", "search", "sign_up", "login",
    "add_to_cart", "remove_from_cart", "begin_checkout", "purchase", "refund", "assistant_message",
}


class EventIn(BaseModel):
    event_id: UUID = Field(default_factory=uuid4)
    anonymous_id: UUID
    session_id: UUID
    event_name: str
    schema_version: int = Field(default=1, ge=1, le=32767)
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

    @model_validator(mode="after")
    def validate_event_properties(self):
        required = {
            "view_product": "product_id",
            "add_to_cart": "product_id",
            "remove_from_cart": "product_id",
            "search": "query",
            "purchase": "order_id",
            "refund": "order_id",
        }
        field = required.get(self.event_name)
        if field:
            value=self.properties.get(field)
            if value is None or not str(value).strip():
                raise ValueError(f"properties.{field} là bắt buộc với event {self.event_name}")
            if field=="query" and not isinstance(value,str):
                raise ValueError("properties.query phải là chuỗi")
        if self.event_name in {"purchase", "refund"} and "value" in self.properties:
            try:
                amount = float(self.properties["value"])
            except (TypeError, ValueError):
                raise ValueError("properties.value phải là số không âm")
            if not isfinite(amount) or amount < 0:
                raise ValueError("properties.value phải là số không âm")
        if self.event_name in {"add_to_cart", "remove_from_cart"} and "quantity" in self.properties:
            try:
                raw_quantity=self.properties["quantity"]
                if isinstance(raw_quantity,bool):
                    raise ValueError
                quantity = float(raw_quantity)
            except (TypeError, ValueError):
                raise ValueError("properties.quantity phải là số nguyên dương")
            if not isfinite(quantity) or not quantity.is_integer() or quantity <= 0:
                raise ValueError("properties.quantity phải là số nguyên dương")
        return self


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

    @field_validator("image_url")
    @classmethod
    def validate_product_image(cls, value: str | None) -> str | None:
        return _validate_media_url(value)

    @field_validator("images")
    @classmethod
    def validate_product_gallery(cls, value: list[str] | None) -> list[str] | None:
        if value is not None:
            return [_validate_media_url(item) or "" for item in value]
        return value


class OrderStatusUpdate(BaseModel):
    status: str
    payment_status: str | None = None


class ProductImageUrlImport(BaseModel):
    source_urls: list[str] = Field(min_length=1, max_length=12)

    @field_validator("source_urls")
    @classmethod
    def validate_source_urls(cls, values: list[str]) -> list[str]:
        checked=[]
        for value in values:
            value=value.strip()
            parsed=urlsplit(value)
            host=(parsed.hostname or "").lower()
            if parsed.scheme!="https" or not host or parsed.username or parsed.password or parsed.fragment:
                raise ValueError("Nguồn ảnh phải là URL HTTPS công khai hợp lệ")
            if host in {"localhost","metadata.google.internal"} or host.endswith(".local"):
                raise ValueError("Không nhận địa chỉ nội bộ làm nguồn ảnh")
            if value not in checked: checked.append(value)
        return checked


class CategoryWrite(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    slug: str | None = Field(None, max_length=140)
    parent_id: int | None = Field(None, ge=1)
    icon: str | None = Field(None, max_length=100)
    sort_order: int = Field(default=0, ge=0, le=10000)
    active: bool = True


class BrandWrite(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    slug: str | None = Field(None, max_length=140)
    logo_url: str | None = Field(None, max_length=1000)
    active: bool = True

    @field_validator("logo_url")
    @classmethod
    def validate_logo_url(cls, value: str | None) -> str | None:
        return _validate_media_url(value)


class BannerWrite(BaseModel):
    title: str = Field(min_length=2, max_length=180)
    subtitle: str = Field(default="", max_length=500)
    image_url: str | None = Field(None, max_length=1000)
    link_url: str = Field(default="/shop", max_length=1000)
    position: str = Field(default="home_hero", max_length=40)
    sort_order: int = Field(default=0, ge=0, le=10000)
    active: bool = True
    starts_at: datetime | None = None
    ends_at: datetime | None = None

    @field_validator("image_url")
    @classmethod
    def validate_image_url(cls, value: str | None) -> str | None:
        return _validate_media_url(value)

    @field_validator("link_url")
    @classmethod
    def validate_link_url(cls, value: str) -> str:
        value=value.strip()
        parsed=urlsplit(value)
        if value.startswith("/") and not value.startswith("//"):
            return value
        if parsed.scheme in {"http","https"} and parsed.netloc and not parsed.username and not parsed.password:
            return value
        raise ValueError("Đường dẫn banner phải là URL nội bộ hoặc http(s) hợp lệ")

    @model_validator(mode="after")
    def validate_schedule(self):
        if self.starts_at and self.ends_at:
            starts=self.starts_at.replace(tzinfo=None) if self.starts_at.tzinfo else self.starts_at
            ends=self.ends_at.replace(tzinfo=None) if self.ends_at.tzinfo else self.ends_at
            if ends<=starts: raise ValueError("Thời điểm kết thúc phải sau thời điểm bắt đầu")
        return self


class CouponWrite(BaseModel):
    code: str = Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")
    discount_type: str
    discount_value: float = Field(gt=0)
    minimum_subtotal: float = Field(default=0, ge=0)
    max_discount: float | None = Field(None, gt=0)
    usage_limit: int | None = Field(None, ge=1)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    active: bool = True

    @field_validator("discount_type")
    @classmethod
    def validate_discount_type(cls, value: str) -> str:
        if value not in {"percent", "fixed"}:
            raise ValueError("discount_type phải là percent hoặc fixed")
        return value

    @field_validator("code")
    @classmethod
    def normalize_code(cls, value: str) -> str:
        return value.strip().upper()


def _validate_media_url(value: str | None) -> str | None:
    if value is None or not value.strip(): return None
    value=value.strip();parsed=urlsplit(value)
    if value.startswith("/static/"):
        return value
    if parsed.scheme in {"http","https"} and parsed.netloc and not parsed.username and not parsed.password:
        return value
    raise ValueError("Ảnh chỉ được dùng URL https hoặc đường dẫn /static/")


class ReviewModeration(BaseModel):
    active: bool
