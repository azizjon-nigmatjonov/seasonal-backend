from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from seasonal_common.caller import AdminCaller, AnyCaller, Caller, InternalOnly, UserCaller
from seasonal_common.limits import RateLimiter
from seasonal_common.photos import delete_photos, photo_response, save_photo
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import schemas as sc
from .models import Availability, Instructor, Review, Trip, database

Db = Annotated[Session, Depends(database.get)]

instructors = APIRouter(prefix="/instructors", tags=["instructors"], dependencies=[InternalOnly])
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


# --- moderation, called by the content service -----------------------------------------

_MODELS = {"instructor": Instructor, "review": Review, "trip": Trip}
Kind = Literal["instructor", "review", "trip"]


def _load(db: Session, kind: Kind, target_id: int):
    x = db.get(_MODELS[kind], target_id)
    if x is None:
        raise error(404, "not_found")
    return x


@moderation.get("/{kind}/{target_id}")
def target(kind: Kind, target_id: int, db: Db) -> dict:
    x = _load(db, kind, target_id)
    titles = {"instructor": "name", "trip": "meeting_point", "review": "text"}
    title = getattr(x, titles[kind])[:120]
    owner = x.owner_id if kind == "trip" else x.user_id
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
