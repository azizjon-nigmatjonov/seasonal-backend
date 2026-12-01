"""Groups going to the mountain: who comes, with which car, and who decides."""

import logging
from collections.abc import Iterable
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Query
from seasonal_common.caller import AnyCaller, Caller, InternalOnly, UserCaller
from seasonal_common.db import utcnow
from seasonal_common.limits import RateLimiter
from seasonal_common.settings import get_settings
from seasonal_common.siblings import ServiceDown, call
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import schemas as sc
from .models import MemberStatus, Trip, TripMember
from .notices import tell, untell
from .routes import Db, error

log = logging.getLogger("seasonal.trips")

trips = APIRouter(prefix="/trips", tags=["trips"], dependencies=[InternalOnly])

open_limit = RateLimiter(10, 86400)
ask_limit = RateLimiter(20, 86400)

# The group still finds each other on the way and on the way back.
ON_THE_WAY = timedelta(hours=24)
AHEAD = timedelta(days=180)
CONTACTS = {"phone", "telegram"}


def fetch_profiles(ids: Iterable[int]) -> dict[int, dict]:
    """Photos, experience and contacts are kept by the identity service."""
    url = f"{get_settings().identity_url}/internal/profiles"
    try:
        rows = call("POST", url, json={"ids": sorted(set(ids))}, timeout=3)
    except ServiceDown as exc:
        log.warning("profiles: %s", exc)
        return {}  # names and cars are still worth showing
    return {p.pop("id"): p for p in rows}


def who(trip: Trip, status: MemberStatus) -> list[TripMember]:
    return [p for p in trip.people if p.status == status]


def members(trip: Trip) -> list[TripMember]:
    return who(trip, MemberStatus.member)


def of(trip: Trip, user_id: int | None) -> TripMember | None:
    return next((p for p in trip.people if p.user_id == user_id), None)


def status_of(trip: Trip, caller: Caller) -> str | None:
    if caller.user_id is None:
        return None
    if trip.owner_id == caller.user_id:
        return "owner"
    p = of(trip, caller.user_id)
    return p.status.value if p else None


def trips_out(rows: list[Trip], caller: Caller, *, full: bool = False) -> list[sc.TripOut]:
    """Guests: numbers only. With an account: also names, photos and experience.
    Inside the group (``full``): contacts. The owner: those who asked, with contacts."""
    known = caller.user_id is not None
    profiles = fetch_profiles(p.user_id for t in rows for p in t.people) if known and rows else {}

    def person(t: Trip, p: TripMember, contacts: bool) -> sc.PersonOut:
        me = p.user_id == caller.user_id
        shown = {
            k: v
            for k, v in profiles.get(p.user_id, {}).items()
            if k not in CONTACTS or contacts or me
        }
        return sc.PersonOut(
            user_id=p.user_id,
            username=p.username,
            owner=p.user_id == t.owner_id,
            me=me,
            has_car=p.has_car,
            free_seats=p.free_seats,
            message=p.message if contacts and p.status == MemberStatus.asked else "",
            **shown,
        )

    out = []
    for t in rows:
        mine = status_of(t, caller)
        going, asked = members(t), who(t, MemberStatus.asked)
        seats = sum(p.free_seats for p in going)
        riders = sum(not p.has_car for p in going)
        # Contacts stop being shown when the trip is long over.
        fresh = full and t.starts_at + ON_THE_WAY * 2 > utcnow()
        inside = mine in ("owner", "member") and fresh
        owner = of(t, t.owner_id)
        out.append(
            sc.TripOut(
                id=t.id,
                resort=t.resort,
                starts_at=t.starts_at,
                meeting_point=t.meeting_point,
                size=t.size,
                people=len(going),
                cars=sum(p.has_car for p in going),
                free_seats=max(0, seats - riders),
                need_seats=max(0, riders - seats),
                note=t.note,
                my_status=mine,
                owner=owner.username if owner and known else None,
                members=[person(t, p, inside) for p in going] if known else [],
                requests_count=len(asked) if mine == "owner" else 0,
                requests=[person(t, p, fresh) for p in asked] if mine == "owner" and full else [],
            )
        )
    return out


def one(db: Session, trip: Trip, caller: Caller) -> sc.TripOut:
    db.refresh(trip)
    return trips_out([trip], caller, full=True)[0]


def load(db: Session, trip_id: int) -> Trip:
    t = db.get(Trip, trip_id)
    if t is None or t.blocked or t.deleted or t.cancelled:
        raise error(404, "not_found")
    return t


def load_own(db: Session, trip_id: int, user: Caller) -> Trip:
    t = load(db, trip_id)
    if t.owner_id != user.user_id:
        raise error(403, "not_yours")
    return t


def load_before_start(db: Session, trip_id: int) -> Trip:
    t = load(db, trip_id)
    if t.starts_at <= utcnow():
        raise error(409, "already_started")
    return t


def check_time(starts_at) -> None:
    if starts_at <= utcnow():
        raise error(422, "starts_in_the_past")
    if starts_at > utcnow() + AHEAD:
        raise error(422, "too_far_ahead")


def car(data: sc.CarIn) -> dict:
    return {"has_car": data.has_car, "free_seats": data.free_seats if data.has_car else 0}


@trips.get("", response_model=list[sc.TripOut])
def list_trips(
    caller: AnyCaller,
    db: Db,
    resort: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 50,
):
    in_group = select(TripMember.trip_id).where(
        TripMember.user_id == caller.user_id, TripMember.status == MemberStatus.member
    )
    going = and_(Trip.starts_at > utcnow() - ON_THE_WAY, Trip.id.in_(in_group))
    where = [
        or_(Trip.starts_at > utcnow(), going) if caller.user_id else Trip.starts_at > utcnow(),
        Trip.blocked.is_(False),
        Trip.deleted.is_(False),
        Trip.cancelled.is_(False),
    ]
    if resort:
        where.append(Trip.resort == resort)
    rows = db.scalars(select(Trip).where(*where).order_by(Trip.starts_at).limit(limit))
    return trips_out(list(rows), caller)


@trips.post("", response_model=sc.TripOut, status_code=201)
def open_trip(data: sc.TripIn, user: UserCaller, db: Db):
    check_time(data.starts_at)
    open_limit.check(f"user:{user.user_id}")
    t = Trip(owner_id=user.user_id, **data.model_dump(exclude={"has_car", "free_seats"}))
    t.people.append(
        TripMember(
            user_id=user.user_id,
            username=user.username or "",
            status=MemberStatus.member,
            **car(data),
        )
    )
    db.add(t)
    db.commit()
    return one(db, t, user)


@trips.get("/{trip_id}", response_model=sc.TripOut)
def get(trip_id: int, caller: AnyCaller, db: Db):
    return one(db, load(db, trip_id), caller)


@trips.put("/{trip_id}", response_model=sc.TripOut)
def edit(trip_id: int, data: sc.TripPatch, user: UserCaller, db: Db):
    t = load_own(db, trip_id, user)
    if data.starts_at != t.starts_at:
        check_time(data.starts_at)
    if data.size < len(members(t)):
        raise error(409, "size_too_small")
    moved = (t.starts_at, t.meeting_point) != (data.starts_at, data.meeting_point)
    for key, value in data.model_dump().items():
        setattr(t, key, value)
    if moved:
        told = [p.user_id for p in members(t) + who(t, MemberStatus.asked)]
        tell(db, t, "changed", user.username or "", *(i for i in told if i != user.user_id))
    db.commit()
    return one(db, t, user)


@trips.delete("/{trip_id}", status_code=204)
def cancel(trip_id: int, user: UserCaller, db: Db) -> None:
    t = load_own(db, trip_id, user)
    t.cancelled = True
    told = [p.user_id for p in members(t) + who(t, MemberStatus.asked)]
    tell(db, t, "cancelled", user.username or "", *(i for i in told if i != user.user_id))
    db.commit()


@trips.post("/{trip_id}/ask", response_model=sc.TripOut)
def ask(trip_id: int, data: sc.AskIn, user: UserCaller, db: Db):
    t = load_before_start(db, trip_id)
    p = of(t, user.user_id)
    if p and p.status == MemberStatus.declined:
        raise error(409, "declined")
    if p is None:
        if len(members(t)) >= t.size:
            raise error(409, "trip_full")
        ask_limit.check(f"user:{user.user_id}")
        t.people.append(
            TripMember(
                user_id=user.user_id,
                username=user.username or "",
                status=MemberStatus.asked,
                message=data.message.strip(),
                **car(data),
            )
        )
        tell(db, t, "asked", user.username or "", t.owner_id)
        try:
            db.commit()
        except IntegrityError:  # two taps at once: the first one counts
            db.rollback()
    return one(db, t, user)


@trips.post("/{trip_id}/leave", response_model=sc.TripOut)
def leave(trip_id: int, user: UserCaller, db: Db):
    """Take a request back, or leave the group."""
    t = load(db, trip_id)
    if t.owner_id == user.user_id:
        raise error(409, "owner_cancels")
    p = of(t, user.user_id)
    if p and p.status != MemberStatus.declined:
        if p.status == MemberStatus.member:
            tell(db, t, "left", p.username, t.owner_id)
        else:
            untell(db, t, "asked", p.username, t.owner_id)
        t.people.remove(p)
        db.commit()
    return one(db, t, user)


@trips.put("/{trip_id}/car", response_model=sc.TripOut)
def set_car(trip_id: int, data: sc.CarIn, user: UserCaller, db: Db):
    """Everybody in the group, only about their own car."""
    t = load(db, trip_id)
    p = of(t, user.user_id)
    if p is None or p.status != MemberStatus.member:
        raise error(403, "not_in_group")
    for key, value in car(data).items():
        setattr(p, key, value)
    db.commit()
    return one(db, t, user)


def load_person(t: Trip, user_id: int, *allowed: MemberStatus) -> TripMember:
    p = of(t, user_id)
    if p is None or user_id == t.owner_id or p.status not in allowed:
        raise error(404, "not_found")
    return p


@trips.post("/{trip_id}/people/{user_id}/accept", response_model=sc.TripOut)
def accept(trip_id: int, user_id: int, user: UserCaller, db: Db):
    t = load_own(db, trip_id, user)
    p = load_person(t, user_id, MemberStatus.asked)
    if len(members(t)) >= t.size:
        raise error(409, "trip_full")
    p.status = MemberStatus.member
    tell(db, t, "accepted", user.username or "", user_id)
    db.commit()
    return one(db, t, user)


@trips.post("/{trip_id}/people/{user_id}/decline", response_model=sc.TripOut)
def decline(trip_id: int, user_id: int, user: UserCaller, db: Db):
    """Also takes a member out of the group."""
    t = load_own(db, trip_id, user)
    p = load_person(t, user_id, MemberStatus.asked, MemberStatus.member)
    kind = "removed" if p.status == MemberStatus.member else "declined"
    p.status = MemberStatus.declined
    tell(db, t, kind, user.username or "", user_id)
    db.commit()
    return one(db, t, user)
