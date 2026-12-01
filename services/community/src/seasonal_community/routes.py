from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from seasonal_common.caller import AdminCaller, AnyCaller, Caller, InternalOnly, UserCaller
from seasonal_common.db import utcnow
from seasonal_common.limits import RateLimiter
from seasonal_common.photos import delete_photos, photo_response, save_photo
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import schemas as sc
from .models import Availability, Instructor, Meetup, MeetupGuest, Review, database

Db = Annotated[Session, Depends(database.get)]

instructors = APIRouter(prefix="/instructors", tags=["instructors"], dependencies=[InternalOnly])
meetups = APIRouter(prefix="/meetups", tags=["meetups"], dependencies=[InternalOnly])
moderation = APIRouter(
    prefix="/internal/moderation", tags=["internal"], dependencies=[InternalOnly]
)

contact_limit = RateLimiter(30, 3600)
create_limit = RateLimiter(10, 86400)


def error(code: int, detail: str) -> HTTPException:
    return HTTPException(code, detail=detail)


# --- instructors -----------------------------------------------------------------------


def shown(i: Instructor) -> list[Review]:
    return [r for r in i.reviews if not (r.blocked or r.deleted)]


def instructor_out(i: Instructor, caller: Caller) -> sc.InstructorOut:
    reviews = shown(i)
    return sc.InstructorOut(
        id=i.id,
        name=i.name,
        photo=f"/api/instructors/photos/{i.photo}" if i.photo else None,
        disciplines=i.disciplines,
        languages=i.languages,
        resorts=i.resorts,
        experience_years=i.experience_years,
        bio=i.bio,
        hourly_uzs=i.hourly_uzs,
        prices=i.prices,
        availability=i.availability.value,
        verified=i.verified,
        rating=round(sum(r.stars for r in reviews) / len(reviews), 1) if reviews else None,
        reviews_count=len(reviews),
        mine=caller.user_id == i.user_id,
    )


def load_instructor(db: Session, instructor_id: int) -> Instructor:
    i = db.get(Instructor, instructor_id)
    if i is None or i.blocked or i.deleted:
        raise error(404, "not_found")
    return i


@instructors.get("", response_model=sc.InstructorPage)
def list_instructors(
    caller: AnyCaller,
    db: Db,
    discipline: Literal["ski", "snowboard"] | None = None,
    language: Literal["uz", "ru", "en"] | None = None,
    resort: str | None = None,
    max_hourly: Annotated[int | None, Query(ge=0)] = None,
    available: bool = False,
    sort: Literal["rating", "cheap", "experience"] = "rating",
    limit: Annotated[int, Query(ge=1, le=50)] = 24,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    where = [Instructor.blocked.is_(False), Instructor.deleted.is_(False)]
    if max_hourly is not None:
        where.append(Instructor.hourly_uzs <= max_hourly)
    if available:
        where.append(Instructor.availability == Availability.available)
    rows = [
        instructor_out(i, caller)
        for i in db.scalars(select(Instructor).where(*where))
        if (not discipline or discipline in i.disciplines)
        and (not language or language in i.languages)
        and (not resort or resort in i.resorts)
    ]
    if sort == "cheap":
        rows.sort(key=lambda i: i.hourly_uzs)
    elif sort == "experience":
        rows.sort(key=lambda i: -i.experience_years)
    else:
        # A single 5-star review should not outrank forty at 4.9.
        rows.sort(
            key=lambda i: -(((i.rating or 4) * i.reviews_count + 4 * 5) / (i.reviews_count + 5))
        )
    return {"items": rows[offset : offset + limit], "total": len(rows)}


@instructors.get("/photos/{name}")
def photo(name: str, db: Db) -> FileResponse:
    # The photo of a blocked profile is hidden with it.
    shown = db.scalar(
        select(Instructor.id)
        .where(Instructor.photo == name)
        .where(Instructor.blocked.is_(False), Instructor.deleted.is_(False))
    )
    if not shown:
        raise error(404, "not_found")
    return photo_response("community", name)


def my_profile_out(i: Instructor, user: Caller) -> sc.MyProfileOut:
    return sc.MyProfileOut(
        **instructor_out(i, user).model_dump(), phone=i.phone, telegram=i.telegram
    )


@instructors.get("/me", response_model=sc.MyProfileOut | None)
def my_profile(user: UserCaller, db: Db):
    i = db.scalar(select(Instructor).where(Instructor.user_id == user.user_id))
    return my_profile_out(i, user) if i and not i.deleted else None


@instructors.put("/me", response_model=sc.MyProfileOut)
def save_profile(data: sc.InstructorIn, user: UserCaller, db: Db):
    """Create or change my profile. Free, without commission."""
    i = db.scalar(select(Instructor).where(Instructor.user_id == user.user_id))
    if i is None:
        i = Instructor(user_id=user.user_id)
        db.add(i)
    elif i.blocked:
        raise error(409, "blocked")
    values = data.model_dump()
    values["availability"] = Availability(values["availability"])
    for key, value in values.items():
        setattr(i, key, value)
    i.deleted = False
    db.commit()
    db.refresh(i)
    return my_profile_out(i, user)


@instructors.delete("/me", status_code=204)
def remove_profile(user: UserCaller, db: Db) -> None:
    i = db.scalar(select(Instructor).where(Instructor.user_id == user.user_id))
    if i:
        old, i.photo, i.deleted = i.photo, None, True
        db.commit()
        delete_photos("community", old)


@instructors.post("/me/photo", response_model=sc.InstructorOut)
def set_photo(file: UploadFile, user: UserCaller, db: Db):
    i = db.scalar(select(Instructor).where(Instructor.user_id == user.user_id))
    if i is None or i.deleted or i.blocked:
        raise error(404, "not_found")
    old, i.photo = i.photo, save_photo("community", file)
    db.commit()
    delete_photos("community", old)
    return instructor_out(i, user)


@instructors.get("/{instructor_id}", response_model=sc.InstructorOut)
def get_instructor(instructor_id: int, caller: AnyCaller, db: Db):
    return instructor_out(load_instructor(db, instructor_id), caller)


@instructors.post("/{instructor_id}/contact", response_model=sc.ContactOut)
def contact(instructor_id: int, caller: AnyCaller, db: Db):
    contact_limit.check(f"ip:{caller.ip}")
    i = load_instructor(db, instructor_id)
    i.contacts_shown += 1
    db.commit()
    return sc.ContactOut(phone=i.phone, telegram=i.telegram)


@instructors.get("/{instructor_id}/reviews", response_model=list[sc.ReviewOut])
def reviews(instructor_id: int, db: Db):
    rows = sorted(shown(load_instructor(db, instructor_id)), key=lambda r: -r.id)
    return [sc.ReviewOut.model_validate(r, from_attributes=True) for r in rows]


@instructors.put("/{instructor_id}/reviews", response_model=sc.ReviewOut)
def review(instructor_id: int, data: sc.ReviewIn, user: UserCaller, db: Db):
    """One review per person, which they can change."""
    i = load_instructor(db, instructor_id)
    if i.user_id == user.user_id:
        raise error(409, "own_content")
    r = next((r for r in i.reviews if r.user_id == user.user_id), None)
    if r is None:
        r = Review(user_id=user.user_id, username=user.username or "", stars=0)
        i.reviews.append(r)
    elif r.blocked:
        raise error(409, "blocked")
    r.stars, r.text, r.deleted = data.stars, data.text.strip(), False
    db.commit()
    return sc.ReviewOut.model_validate(r, from_attributes=True)


@instructors.post("/{instructor_id}/verify", response_model=sc.InstructorOut)
def verify(instructor_id: int, verified: bool, user: AdminCaller, db: Db):
    i = load_instructor(db, instructor_id)
    i.verified = verified
    db.commit()
    return instructor_out(i, user)


# --- meetups ---------------------------------------------------------------------------


def meetup_out(m: Meetup, caller: Caller) -> sc.MeetupOut:
    joined = any(g.user_id == caller.user_id for g in m.guests)
    inside = joined or (caller.user_id is not None and caller.user_id == m.host_id)
    return sc.MeetupOut(
        id=m.id,
        host=m.host_name,
        kind=m.kind,
        title=m.title,
        text=m.text,
        resort=m.resort,
        starts_at=m.starts_at,
        meeting_point=m.meeting_point,
        seats=m.seats,
        seats_left=m.seats - len(m.guests),
        share_uzs=m.share_uzs,
        telegram=m.telegram if inside else None,
        guests=[g.username for g in m.guests] if inside else [],
        joined=joined,
        mine=inside and not joined,
    )


def load_meetup(db: Session, meetup_id: int) -> Meetup:
    m = db.get(Meetup, meetup_id)
    if m is None or m.blocked or m.deleted or m.cancelled:
        raise error(404, "not_found")
    return m


@meetups.get("", response_model=list[sc.MeetupOut])
def list_meetups(
    caller: AnyCaller,
    db: Db,
    kind: Literal["ride", "ride_together", "group_lesson", "event"] | None = None,
    resort: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
):
    where = [
        Meetup.starts_at > utcnow(),
        Meetup.blocked.is_(False),
        Meetup.deleted.is_(False),
        Meetup.cancelled.is_(False),
    ]
    if kind:
        where.append(Meetup.kind == kind)
    if resort:
        where.append(Meetup.resort == resort)
    rows = db.scalars(select(Meetup).where(*where).order_by(Meetup.starts_at).limit(limit))
    return [meetup_out(m, caller) for m in rows]


@meetups.post("", response_model=sc.MeetupOut, status_code=201)
def create_meetup(data: sc.MeetupIn, user: UserCaller, db: Db):
    create_limit.check(f"meetup:{user.user_id}")
    if data.starts_at <= utcnow():
        raise error(422, "starts_in_the_past")
    m = Meetup(**data.model_dump(), host_id=user.user_id, host_name=user.username or "")
    db.add(m)
    db.commit()
    db.refresh(m)
    return meetup_out(m, user)


@meetups.post("/{meetup_id}/join", response_model=sc.MeetupOut)
def join(meetup_id: int, user: UserCaller, db: Db):
    m = load_meetup(db, meetup_id)
    if m.host_id == user.user_id:
        raise error(409, "own_content")
    if m.starts_at <= utcnow():
        raise error(409, "already_started")
    if not any(g.user_id == user.user_id for g in m.guests):
        if len(m.guests) >= m.seats:
            raise error(409, "no_seats")
        m.guests.append(MeetupGuest(user_id=user.user_id, username=user.username or ""))
        db.commit()
    return meetup_out(m, user)


@meetups.post("/{meetup_id}/leave", response_model=sc.MeetupOut)
def leave(meetup_id: int, user: UserCaller, db: Db):
    m = load_meetup(db, meetup_id)
    m.guests = [g for g in m.guests if g.user_id != user.user_id]
    db.commit()
    return meetup_out(m, user)


@meetups.delete("/{meetup_id}", status_code=204)
def cancel(meetup_id: int, user: UserCaller, db: Db) -> None:
    m = load_meetup(db, meetup_id)
    if m.host_id != user.user_id:
        raise error(403, "not_yours")
    m.cancelled = True
    db.commit()


# --- moderation, called by the content service -----------------------------------------

_MODELS = {"instructor": Instructor, "review": Review, "meetup": Meetup}
Kind = Literal["instructor", "review", "meetup"]


def _load(db: Session, kind: Kind, target_id: int):
    x = db.get(_MODELS[kind], target_id)
    if x is None:
        raise error(404, "not_found")
    return x


@moderation.get("/{kind}/{target_id}")
def target(kind: Kind, target_id: int, db: Db) -> dict:
    x = _load(db, kind, target_id)
    title = x.name if kind == "instructor" else x.title if kind == "meetup" else x.text[:120]
    owner = x.host_id if kind == "meetup" else x.user_id
    return {
        "title": title,
        "owner_id": owner,
        "live": not (x.blocked or x.deleted),
        "cleared": x.cleared_by_admin,
    }


@moderation.post("/{kind}/{target_id}/{action}")
def moderate(
    kind: Kind, target_id: int, action: Literal["block", "restore", "delete"], db: Db
) -> dict:
    x = _load(db, kind, target_id)
    if action == "delete":
        x.deleted = True
        if kind == "instructor":
            delete_photos("community", x.photo)
            x.photo = None
    else:
        x.blocked = action == "block"
        x.cleared_by_admin = x.cleared_by_admin or action == "restore"
    db.commit()
    return {"ok": True}
