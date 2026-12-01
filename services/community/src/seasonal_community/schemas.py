from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, Field
from seasonal_common.contacts import telegram_name, uz_phone

Discipline = Literal["ski", "snowboard"]
Language = Literal["uz", "ru", "en"]


Phone = Annotated[str, AfterValidator(uz_phone)]
Telegram = Annotated[str | None, AfterValidator(telegram_name)]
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


class CarIn(BaseModel):
    has_car: bool = False
    free_seats: int = Field(default=0, ge=0, le=8)


class AskIn(CarIn):
    message: str = Field(default="", max_length=300)


class TripPatch(BaseModel):
    starts_at: AwareDatetime
    meeting_point: str = Field(min_length=2, max_length=120)
    size: int = Field(ge=2, le=30)
    note: str = Field(default="", max_length=500)


class TripIn(TripPatch, CarIn):
    resort: Literal["amirsoy"] = "amirsoy"


class PersonOut(BaseModel):
    """One person of a group, with what the caller may see."""

    user_id: int
    username: str
    owner: bool
    me: bool
    has_car: bool
    free_seats: int
    message: str
    photo: str | None = None
    ski_years: int | None = None
    snowboard_years: int | None = None
    hobbies: str | None = None
    phone: str | None = None
    telegram: str | None = None


class TripOut(BaseModel):
    id: int
    resort: str
    starts_at: datetime
    meeting_point: str
    size: int
    people: int
    cars: int
    free_seats: int
    # People who have no seat in any of the group's cars.
    need_seats: int
    note: str
    my_status: Literal["owner", "member", "asked", "declined"] | None
    # Names are for people with an account.
    owner: str | None
    members: list[PersonOut]
    # For the owner.
    requests_count: int
    requests: list[PersonOut]


class NoticeOut(BaseModel):
    id: int
    kind: str
    trip_id: int
    actor: str
    starts_at: datetime
    meeting_point: str
    created_at: datetime
    read: bool
    # False: the trip is gone, so there is nothing to open.
    open: bool


class RequestOut(BaseModel):
    """Somebody waits for the owner's answer."""

    trip_id: int
    user_id: int
    username: str
    photo: str | None = None
    starts_at: datetime
    meeting_point: str
    # The group must get bigger before anybody else can be accepted.
    full: bool


class NoticesOut(BaseModel):
    unread: int
    requests: list[RequestOut]
    items: list[NoticeOut]


class TelegramOut(BaseModel):
    # None: this server has no bot.
    bot: str | None
    linked: bool


class TelegramLinkIn(BaseModel):
    lang: Literal["uz", "ru", "en"] = "uz"


class TelegramLinkOut(BaseModel):
    url: str
