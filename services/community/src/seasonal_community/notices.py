"""What people are told. A Telegram bot would send from ``tell`` too."""

from datetime import timedelta

from fastapi import APIRouter
from seasonal_common.caller import InternalOnly, UserCaller
from seasonal_common.db import utcnow
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from . import schemas as sc
from .models import MemberStatus, Notice, Trip, TripMember
from .profiles import fetch_profiles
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


def waiting(db: Session, owner_id: int) -> list[sc.RequestOut]:
    """People who wait for this owner's answer. Looking at it changes nothing:
    it stays until the owner answers, the person takes it back, or the trip starts."""
    rows = db.execute(
        select(TripMember, Trip)
        .join(Trip, Trip.id == TripMember.trip_id)
        .where(
            Trip.owner_id == owner_id,
            TripMember.status == MemberStatus.asked,
            Trip.starts_at > utcnow(),
            Trip.cancelled.is_(False),
            Trip.blocked.is_(False),
            Trip.deleted.is_(False),
        )
        .order_by(Trip.starts_at, TripMember.id)
        .limit(50)
    ).all()
    profiles = fetch_profiles(p.user_id for p, _ in rows) if rows else {}
    return [
        sc.RequestOut(
            trip_id=t.id,
            user_id=p.user_id,
            username=p.username,
            photo=profiles.get(p.user_id, {}).get("photo"),
            starts_at=t.starts_at,
            meeting_point=t.meeting_point,
            full=sum(m.status == MemberStatus.member for m in t.people) >= t.size,
        )
        for p, t in rows
    ]


@notifications.get("", response_model=sc.NoticesOut)
def mine(user: UserCaller, db: Db):
    requests = waiting(db, user.user_id)
    # Requests are counted until answered, whether they were looked at or not.
    unread = select(func.count()).where(
        Notice.user_id == user.user_id, Notice.read_at.is_(None), Notice.kind != "asked"
    )
    pending = {(r.trip_id, r.username) for r in requests}
    rows = [
        n
        for n in db.scalars(
            select(Notice)
            .where(Notice.user_id == user.user_id)
            .order_by(Notice.id.desc())
            .limit(30 + len(pending))
        )
        if n.kind != "asked" or (n.trip_id, n.actor) not in pending
    ]
    return sc.NoticesOut(
        unread=(db.scalar(unread) or 0) + len(requests),
        requests=requests,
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
            for n in rows[:30]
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
