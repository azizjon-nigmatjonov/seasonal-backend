import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, Field

Discipline = Literal["ski", "snowboard"]
Language = Literal["uz", "ru", "en"]


def _phone(v: str) -> str:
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


Phone = Annotated[str, AfterValidator(_phone)]
Telegram = Annotated[str | None, AfterValidator(_telegram)]
Price = Annotated[int, Field(ge=10_000, le=50_000_000)]


class PriceRow(BaseModel):
    title: str = Field(max_length=60)
    hours: float = Field(gt=0, le=12)
    people: int = Field(default=1, ge=1, le=20)
    price_uzs: Price


class InstructorIn(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    disciplines: list[Discipline] = Field(min_length=1, max_length=2)
    languages: list[Language] = Field(min_length=1, max_length=3)
    resorts: list[str] = Field(default=["amirsoy"], min_length=1, max_length=5)
    experience_years: int = Field(ge=0, le=60)
    bio: str = Field(default="", max_length=2000)
    phone: Phone
    telegram: Telegram = None
    hourly_uzs: Price
    prices: list[PriceRow] = Field(default=[], max_length=10)
    availability: Literal["available", "busy", "off_season"] = "available"


class InstructorOut(BaseModel):
    id: int
    name: str
    photo: str | None
    disciplines: list[str]
    languages: list[str]
    resorts: list[str]
    experience_years: int
    bio: str
    hourly_uzs: int
    prices: list[PriceRow]
    availability: str
    verified: bool
    rating: float | None
    reviews_count: int
    mine: bool


class MyProfileOut(InstructorOut):
    """Only for its owner: the contacts too, to edit them."""

    phone: str
    telegram: str | None


class InstructorPage(BaseModel):
    items: list[InstructorOut]
    total: int


class ContactOut(BaseModel):
    phone: str
    telegram: str | None


class ReviewIn(BaseModel):
    stars: int = Field(ge=1, le=5)
    text: str = Field(default="", max_length=1000)


class ReviewOut(BaseModel):
    id: int
    username: str
    stars: int
    text: str
    created_at: datetime


class MeetupIn(BaseModel):
    kind: Literal["ride", "ride_together", "group_lesson", "event"]
    title: str = Field(min_length=3, max_length=100)
    text: str = Field(default="", max_length=1500)
    resort: str = Field(default="amirsoy", max_length=40)
    starts_at: AwareDatetime
    meeting_point: str = Field(default="", max_length=120)
    seats: int = Field(ge=1, le=60)
    share_uzs: int = Field(default=0, ge=0, le=5_000_000)
    telegram: Telegram = None


class MeetupOut(BaseModel):
    id: int
    host: str
    kind: str
    title: str
    text: str
    resort: str
    starts_at: datetime
    meeting_point: str
    seats: int
    seats_left: int
    share_uzs: int
    # Only people who joined see the contact and the other names.
    telegram: str | None
    guests: list[str]
    joined: bool
    mine: bool
