import enum
import secrets
from datetime import datetime
from typing import Any

from seasonal_common.db import Database, UTCDateTime, utcnow
from seasonal_common.settings import get_settings
from sqlalchemy import (
    JSON,
    Boolean,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

database = Database(lambda: get_settings().database_url("content"))


class Base(DeclarativeBase):
    pass


class ArticleStatus(enum.StrEnum):
    pending_agent = "pending_agent"  # waiting for the agent's topic check
    off_topic = "off_topic"  # the agent: not about skiing or snowboarding
    debate = "debate"  # people vote for a day
    published = "published"
    rejected = "rejected"  # lost the debate
    blocked = "blocked"  # complaints upheld; the owner decides
    deleted = "deleted"


class AlertStatus(enum.StrEnum):
    pending_agent = "pending_agent"
    off_topic = "off_topic"
    unconfirmed = "unconfirmed"  # public, marked "n of 5"
    confirmed = "confirmed"  # enough people said it is true
    expired = "expired"  # nobody confirmed it the same day: not kept
    archived = "archived"  # was confirmed, its time has passed: kept
    blocked = "blocked"
    deleted = "deleted"


class ComplaintStatus(enum.StrEnum):
    open = "open"
    upheld = "upheld"
    dismissed = "dismissed"


CATEGORIES = ("news", "event", "resort", "gear", "technique", "safety", "history", "other")
SEVERITIES = ("info", "warning", "danger")


def _enum(e: type[enum.Enum]) -> Enum:
    return Enum(e, native_enum=False, length=24)


class _Submitted:
    """Columns articles and alerts share."""

    id: Mapped[int] = mapped_column(primary_key=True)
    # Exactly what the person wrote. The agent never rewrites it.
    text: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(String(500))
    resort: Mapped[str | None] = mapped_column(String(40))
    lang: Mapped[str] = mapped_column(String(5), default="uz")
    author_id: Mapped[int | None] = mapped_column(Integer, index=True)  # None = a guest
    author_name: Mapped[str | None] = mapped_column(String(24))
    device_id: Mapped[str | None] = mapped_column(String(64))
    # Lets a guest follow what happened to their submission.
    tracking: Mapped[str] = mapped_column(String(32), default=lambda: secrets.token_urlsafe(18))
    agent_reason: Mapped[str | None] = mapped_column(String(500))
    agent_notes: Mapped[list[Any]] = mapped_column(JSON, default=list)
    review_attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_review_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    # Set when blocked, so the owner can put it back as it was.
    status_before_block: Mapped[str | None] = mapped_column(String(24))
    # The owner looked at it and kept it: new complaints can't block it again.
    cleared_by_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Article(_Submitted, Base):
    __tablename__ = "articles"
    __table_args__ = (Index("ix_articles_status_published", "status", "published_at"),)

    status: Mapped[ArticleStatus] = mapped_column(
        _enum(ArticleStatus), default=ArticleStatus.pending_agent
    )
    title: Mapped[str] = mapped_column(String(160), default="")
    summary: Mapped[str] = mapped_column(String(400), default="")
    category: Mapped[str] = mapped_column(String(16), default="other", index=True)
    debate_ends_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), index=True)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # Lowercase text: SQLite's LIKE ignores case for ASCII only.
    search: Mapped[str] = mapped_column(Text, default="")

    votes: Mapped[list["ArticleVote"]] = relationship(cascade="all, delete-orphan", lazy="selectin")

    @property
    def approvals(self) -> int:
        return sum(1 for v in self.votes if v.approve)

    @property
    def rejections(self) -> int:
        return sum(1 for v in self.votes if not v.approve)


class ArticleVote(Base):
    __tablename__ = "article_votes"
    __table_args__ = (UniqueConstraint("article_id", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    article_id: Mapped[int] = mapped_column(
        ForeignKey("articles.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[int] = mapped_column(Integer)
    approve: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Comment(Base):
    """One argument in an article's debate."""

    __tablename__ = "comments"

    id: Mapped[int] = mapped_column(primary_key=True)
    article_id: Mapped[int] = mapped_column(
        ForeignKey("articles.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[int] = mapped_column(Integer)
    username: Mapped[str] = mapped_column(String(24))
    body: Mapped[str] = mapped_column(String(1000))
    blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    cleared_by_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Alert(_Submitted, Base):
    __tablename__ = "alerts"

    status: Mapped[AlertStatus] = mapped_column(
        _enum(AlertStatus), default=AlertStatus.pending_agent, index=True
    )
    title: Mapped[str] = mapped_column(String(160), default="")
    severity: Mapped[str] = mapped_column(String(10), default="warning")
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), index=True)

    confirmations: Mapped[list["AlertConfirmation"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin"
    )


class AlertConfirmation(Base):
    __tablename__ = "alert_confirmations"
    __table_args__ = (UniqueConstraint("alert_id", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    alert_id: Mapped[int] = mapped_column(ForeignKey("alerts.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Complaint(Base):
    """One open question to the community: should this content be blocked?"""

    __tablename__ = "complaints"
    __table_args__ = (Index("ix_complaints_target", "target_type", "target_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    target_type: Mapped[str] = mapped_column(String(16))
    target_id: Mapped[int] = mapped_column(Integer)
    target_title: Mapped[str] = mapped_column(String(200), default="")
    reason: Mapped[str] = mapped_column(String(300))
    opened_by: Mapped[int] = mapped_column(Integer)
    status: Mapped[ComplaintStatus] = mapped_column(
        _enum(ComplaintStatus), default=ComplaintStatus.open, index=True
    )
    # False while the service that owns the content could not be told yet.
    applied: Mapped[bool] = mapped_column(Boolean, default=True)
    # What the owner decided about blocked content: restored | deleted.
    resolution: Mapped[str | None] = mapped_column(String(12))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    closes_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    votes: Mapped[list["ComplaintVote"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin"
    )

    @property
    def supporters(self) -> int:
        return sum(1 for v in self.votes if v.support)

    @property
    def opponents(self) -> int:
        return sum(1 for v in self.votes if not v.support)


class ComplaintVote(Base):
    __tablename__ = "complaint_votes"
    __table_args__ = (UniqueConstraint("complaint_id", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    complaint_id: Mapped[int] = mapped_column(
        ForeignKey("complaints.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[int] = mapped_column(Integer)
    support: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
