import enum
from datetime import datetime

from seasonal_common.db import Database, UTCDateTime, utcnow
from seasonal_common.settings import get_settings
from sqlalchemy import Boolean, Enum, ForeignKey, Integer, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

database = Database(lambda: get_settings().database_url("identity"))


class Base(DeclarativeBase):
    pass


class Role(enum.StrEnum):
    user = "user"
    admin = "admin"


class TokenKind(enum.StrEnum):
    verify_email = "verify_email"
    reset_password = "reset_password"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    # As typed; username_key is the lowercase form that must be unique.
    username: Mapped[str] = mapped_column(String(24))
    username_key: Mapped[str] = mapped_column(String(24), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    recovery_hash: Mapped[str] = mapped_column(String(64))
    # Optional, added later in settings. Only a verified address gets reset links.
    email: Mapped[str | None] = mapped_column(String(254), unique=True, index=True)
    email_verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # Seen by people in the same trip group. Not checked by SMS, so never used
    # for signing in.
    phone: Mapped[str | None] = mapped_column(String(20))
    telegram: Mapped[str | None] = mapped_column(String(32))
    # Seen by anybody with an account.
    photo: Mapped[str | None] = mapped_column(String(40))
    ski_years: Mapped[int | None] = mapped_column(Integer)
    snowboard_years: Mapped[int | None] = mapped_column(Integer)
    hobbies: Mapped[str | None] = mapped_column(String(200))
    role: Mapped[Role] = mapped_column(Enum(Role, native_enum=False, length=16), default=Role.user)
    locale: Mapped[str] = mapped_column(String(5), default="uz")
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    # Part of every session token: raising it signs the user out everywhere.
    session_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class AuthToken(Base):
    __tablename__ = "auth_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[TokenKind] = mapped_column(Enum(TokenKind, native_enum=False, length=20))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    # The address a verify link was sent to: a later change must not verify.
    email: Mapped[str | None] = mapped_column(String(254))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
