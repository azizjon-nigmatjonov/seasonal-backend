import enum
from datetime import datetime

from seasonal_common.db import Database, UTCDateTime, utcnow
from seasonal_common.settings import get_settings
from sqlalchemy import JSON, Boolean, Enum, Index, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

database = Database(lambda: get_settings().database_url("market"))


class Base(DeclarativeBase):
    pass


class Mode(enum.StrEnum):
    sale = "sale"
    rent = "rent"


class Status(enum.StrEnum):
    active = "active"
    reserved = "reserved"
    closed = "closed"  # sold, or no longer for rent
    blocked = "blocked"
    deleted = "deleted"


def _enum(e: type[enum.Enum]) -> Enum:
    return Enum(e, native_enum=False, length=16)


class Listing(Base):
    """Gear one person sells or rents out. Shops come in the next MVP."""

    __tablename__ = "listings"
    __table_args__ = (Index("ix_listings_status_created", "status", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, index=True)
    owner_name: Mapped[str] = mapped_column(String(24))
    mode: Mapped[Mode] = mapped_column(_enum(Mode))
    category: Mapped[str] = mapped_column(String(16), index=True)
    title: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    brand: Mapped[str | None] = mapped_column(String(40))
    size: Mapped[str | None] = mapped_column(String(40))
    condition: Mapped[str] = mapped_column(String(12))
    price_uzs: Mapped[int] = mapped_column(Integer)
    # What the price is for: the whole thing (sale) or a day (rent).
    price_unit: Mapped[str] = mapped_column(String(8))
    city: Mapped[str] = mapped_column(String(40), default="Tashkent")
    phone: Mapped[str | None] = mapped_column(String(20))
    telegram: Mapped[str | None] = mapped_column(String(40))
    photos: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[Status] = mapped_column(_enum(Status), default=Status.active)
    status_before_block: Mapped[str | None] = mapped_column(String(16))
    cleared_by_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    contacts_shown: Mapped[int] = mapped_column(Integer, default=0)
    search: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)
