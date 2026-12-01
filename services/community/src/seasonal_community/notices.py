"""What people are told. A Telegram bot would send from ``tell`` too."""

from datetime import timedelta

from fastapi import APIRouter
from seasonal_common.caller import InternalOnly, UserCaller
from seasonal_common.db import utcnow
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from . import schemas as sc
from .models import Notice, Trip
from .routes import Db

KEPT = timedelta(days=60)

notifications = APIRouter(
    prefix="/notifications", tags=["notifications"], dependencies=[InternalOnly]
)


def tell(db: Session, trip: Trip, kind: str, actor: str, *user_ids: int) -> None:
    """Not told twice about the same thing before they have read it. Commits with the caller."""
    for user_id in user_ids:
        untell(db, trip, kind, actor, user_id)
        db.execute(
            delete(Notice).where(Notice.user_id == user_id, Notice.created_at < utcnow() - KEPT)
        )
        db.add(Notice(user_id=user_id, kind=kind, trip_id=trip.id, actor=actor))


def untell(db: Session, trip: Trip, kind: str, actor: str, user_id: int) -> None:
    db.execute(
        delete(Notice).where(
            Notice.user_id == user_id,
            Notice.trip_id == trip.id,
            Notice.kind == kind,
            Notice.actor == actor,
            Notice.read_at.is_(None),
        )
    )


@notifications.get("", response_model=sc.NoticesOut)
def mine(user: UserCaller, db: Db):
    own = Notice.user_id == user.user_id
    rows = db.scalars(select(Notice).where(own).order_by(Notice.id.desc()).limit(30))
    return sc.NoticesOut(
        unread=db.scalar(select(func.count()).where(own, Notice.read_at.is_(None))) or 0,
        items=[
            sc.NoticeOut(
                id=n.id,
                kind=n.kind,
                trip_id=n.trip_id,
                actor=n.actor,
                starts_at=n.trip.starts_at,
                meeting_point=n.trip.meeting_point,
                created_at=n.created_at,
                read=n.read_at is not None,
                open=not (n.trip.cancelled or n.trip.blocked or n.trip.deleted),
            )
            for n in rows
        ],
    )


@notifications.post("/read", response_model=sc.NoticesOut)
def read(user: UserCaller, db: Db):
    db.execute(
        update(Notice)
        .where(Notice.user_id == user.user_id, Notice.read_at.is_(None))
        .values(read_at=utcnow())
    )
    db.commit()
    return mine(user, db)
