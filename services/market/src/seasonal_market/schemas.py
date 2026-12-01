import re
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, Field, model_validator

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


def _phone(v: str | None) -> str | None:
    if not v:
        return None
    digits = re.sub(r"\D", "", v)
    if len(digits) == 9:
        digits = "998" + digits
    if not re.fullmatch(r"998\d{9}", digits):
        raise ValueError("an Uzbek phone number, like +998 90 123 45 67")
    return "+" + digits


def _telegram(v: str | None) -> str | None:
    if not v:
        return None
    v = v.strip().removeprefix("https://t.me/").lstrip("@")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", v):
        raise ValueError("a Telegram username")
    return v


Phone = Annotated[str | None, AfterValidator(_phone)]
Telegram = Annotated[str | None, AfterValidator(_telegram)]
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
