from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, Field, model_validator
from seasonal_common.contacts import optional_uz_phone, telegram_name

Category = Literal[
    "ski",
    "snowboard",
    "boots",
    "bindings",
    "poles",
    "helmet",
    "goggles",
    "jacket",
    "pants",
    "gloves",
    "protection",
    "bag",
    "other",
]
Condition = Literal["new", "like_new", "good", "used"]


Phone = Annotated[str | None, AfterValidator(optional_uz_phone)]
Telegram = Annotated[str | None, AfterValidator(telegram_name)]
Price = Annotated[int, Field(ge=1_000, le=1_000_000_000)]


class ListingIn(BaseModel):
    mode: Literal["sale", "rent"]
    category: Category
    title: str = Field(min_length=3, max_length=100)
    description: str = Field(default="", max_length=3000)
    brand: str | None = Field(default=None, max_length=40)
    size: str | None = Field(default=None, max_length=40)
    condition: Condition = "good"
    price_uzs: Price
    city: str = Field(default="Tashkent", max_length=40)
    phone: Phone = None
    telegram: Telegram = None

    @model_validator(mode="after")
    def _reachable(self) -> Self:
        if not (self.phone or self.telegram):
            raise ValueError("contact_required")
        return self


class ListingPatch(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=100)
    description: str | None = Field(default=None, max_length=3000)
    brand: str | None = Field(default=None, max_length=40)
    size: str | None = Field(default=None, max_length=40)
    condition: Condition | None = None
    price_uzs: Price | None = None
    city: str | None = Field(default=None, max_length=40)
    phone: Phone = None
    telegram: Telegram = None
    status: Literal["active", "reserved", "closed"] | None = None


class ListingOut(BaseModel):
    id: int
    owner: str
    mode: str
    category: str
    title: str
    description: str
    brand: str | None
    size: str | None
    condition: str
    price_uzs: int
    price_unit: str
    city: str
    photos: list[str]
    status: str
    mine: bool
    created_at: datetime


class ContactOut(BaseModel):
    phone: str | None
    telegram: str | None


class Page(BaseModel):
    items: list[ListingOut]
    total: int
