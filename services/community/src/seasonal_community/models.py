import enum
from datetime import datetime
from typing import Any

from seasonal_common.db import Database, UTCDateTime, utcnow
from seasonal_common.settings import get_settings
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

database = Database(lambda: get_settings().database_url("community"))


class Base(DeclarativeBase):
    pass


class Availability(enum.StrEnum):
    available = "available"
    busy = "busy"
    off_season = "off_season"


def _enum(e: type[enum.Enum]) -> Enum:
    return Enum(e, native_enum=False, length=16)


class Instructor(Base):
    """A profile its owner made. Nobody is listed without signing up."""

    __tablename__ = "instructors"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(60))
    photo: Mapped[str | None] = mapped_column(String(40))
    disciplines: Mapped[list[str]] = mapped_column(JSON)
    languages: Mapped[list[str]] = mapped_column(JSON)
    resorts: Mapped[list[str]] = mapped_column(JSON)
    experience_years: Mapped[int] = mapped_column(Integer)
    bio: Mapped[str] = mapped_column(Text, default="")
    phone: Mapped[str] = mapped_column(String(20))
    telegram: Mapped[str | None] = mapped_column(String(40))
    hourly_uzs: Mapped[int] = mapped_column(Integer, index=True)
    # More rows of the price list: [{"title", "hours", "people", "price_uzs"}]
    prices: Mapped[list[Any]] = mapped_column(JSON, default=list)
    availability: Mapped[Availability] = mapped_column(
        _enum(Availability), default=Availability.available
    )
    # Set by the owner after a call or a certificate.
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    cleared_by_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    contacts_shown: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)

    reviews: Mapped[list["Review"]] = relationship(cascade="all, delete-orphan", lazy="selectin")


class Review(Base):
    __tablename__ = "reviews"
    __table_args__ = (UniqueConstraint("instructor_id", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    instructor_id: Mapped[int] = mapped_column(
        ForeignKey("instructors.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[int] = mapped_column(Integer)
    username: Mapped[str] = mapped_column(String(24))
    stars: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(String(1000), default="")
    blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    cleared_by_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class MemberStatus(enum.StrEnum):
    asked = "asked"
    member = "member"
    declined = "declined"


class Trip(Base):
    """A group going to the mountain. People ask to join, the owner decides."""

    __tablename__ = "trips"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, index=True)
    resort: Mapped[str] = mapped_column(String(40))
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    meeting_point: Mapped[str] = mapped_column(String(120))
    # People in the group, the owner included.
    size: Mapped[int] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(String(500), default="")
    cancelled: Mapped[bool] = mapped_column(Boolean, default=False)
    blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    cleared_by_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)

    people: Mapped[list["TripMember"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin", order_by="TripMember.id"
    )


class TripMember(Base):
    """Also a request (asked) and a refused one. The owner is the first member."""

    __tablename__ = "trip_members"
    __table_args__ = (UniqueConstraint("trip_id", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    trip_id: Mapped[int] = mapped_column(ForeignKey("trips.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    username: Mapped[str] = mapped_column(String(24))
    status: Mapped[MemberStatus] = mapped_column(_enum(MemberStatus))
    # Everybody says this about their own car. Seats for other people.
    has_car: Mapped[bool] = mapped_column(Boolean, default=False)
    free_seats: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Notice(Base):
    """Something a person should know: a request, an answer, a change of plan."""

    __tablename__ = "notices"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(16))
    trip_id: Mapped[int] = mapped_column(ForeignKey("trips.id", ondelete="CASCADE"), index=True)
    actor: Mapped[str] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # Sent to Telegram, or no longer worth sending.
    telegram_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    trip: Mapped[Trip] = relationship(lazy="joined")


class TelegramLink(Base):
    """Where a person asked to be told. One chat for one account."""

    __tablename__ = "telegram_links"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    chat_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    # The account's session version: a new password ends this too.
    sv: Mapped[int] = mapped_column(Integer)
    lang: Mapped[str] = mapped_column(String(2))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class TelegramCode(Base):
    """Proves to the bot whose account it is. Used once, within minutes."""

    __tablename__ = "telegram_codes"

    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    sv: Mapped[int] = mapped_column(Integer)
    lang: Mapped[str] = mapped_column(String(2))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())


class TelegramRequest(Base):
    """A message with Yes and No that still waits for its owner."""

    __tablename__ = "telegram_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, index=True)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    message_id: Mapped[int] = mapped_column(Integer)
    trip_id: Mapped[int] = mapped_column(Integer)
    person_id: Mapped[int] = mapped_column(Integer)
    lang: Mapped[str] = mapped_column(String(2))
    text: Mapped[str] = mapped_column(Text)
