import enum
from datetime import datetime
from typing import Any

from seasonal_common.db import Database, UTCDateTime, utcnow
from seasonal_common.settings import get_settings
from sqlalchemy import JSON, Boolean, Enum, ForeignKey, Integer, String, Text, UniqueConstraint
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


class Meetup(Base):
    """A ride up, riding together, a shared lesson or an event."""

    __tablename__ = "meetups"

    id: Mapped[int] = mapped_column(primary_key=True)
    host_id: Mapped[int] = mapped_column(Integer, index=True)
    host_name: Mapped[str] = mapped_column(String(24))
    kind: Mapped[str] = mapped_column(String(16), index=True)
    title: Mapped[str] = mapped_column(String(100))
    text: Mapped[str] = mapped_column(String(1500), default="")
    resort: Mapped[str] = mapped_column(String(40))
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    meeting_point: Mapped[str] = mapped_column(String(120), default="")
    seats: Mapped[int] = mapped_column(Integer)
    share_uzs: Mapped[int] = mapped_column(Integer, default=0)
    telegram: Mapped[str | None] = mapped_column(String(40))
    cancelled: Mapped[bool] = mapped_column(Boolean, default=False)
    blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    cleared_by_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)

    guests: Mapped[list["MeetupGuest"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin"
    )


class MeetupGuest(Base):
    __tablename__ = "meetup_guests"
    __table_args__ = (UniqueConstraint("meetup_id", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    meetup_id: Mapped[int] = mapped_column(ForeignKey("meetups.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(Integer)
    username: Mapped[str] = mapped_column(String(24))
