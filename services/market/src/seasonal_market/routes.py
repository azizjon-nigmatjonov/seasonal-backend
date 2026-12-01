from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from seasonal_common.caller import AnyCaller, Caller, InternalOnly, UserCaller
from seasonal_common.limits import RateLimiter
from seasonal_common.photos import delete_photos, is_photo_name, photo_response, save_photo
from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session

from . import schemas as sc
from .models import Listing, Mode, Status, database

Db = Annotated[Session, Depends(database.get)]
PUBLIC = (Status.active, Status.reserved)
MAX_PHOTOS = 6

router = APIRouter(prefix="/listings", tags=["listings"], dependencies=[InternalOnly])
moderation = APIRouter(
    prefix="/internal/moderation/listing", tags=["internal"], dependencies=[InternalOnly]
)

create_limit = RateLimiter(20, 86400)
contact_limit = RateLimiter(30, 3600)


def out(x: Listing, caller: Caller) -> sc.ListingOut:
    return sc.ListingOut(
        id=x.id,
        owner=x.owner_name,
        mode=x.mode.value,
        category=x.category,
        title=x.title,
        description=x.description,
        brand=x.brand,
        size=x.size,
        condition=x.condition,
        price_uzs=x.price_uzs,
        price_unit=x.price_unit,
        city=x.city,
        photos=[f"/api/listings/photos/{p}" for p in x.photos],
        status=x.status.value,
        mine=caller.user_id == x.owner_id,
        created_at=x.created_at,
    )


def set_search(x: Listing) -> None:
    parts = (x.title, x.description, x.brand, x.size, x.category, x.city)
    x.search = " ".join(p for p in parts if p).lower()


def load(db: Session, listing_id: int, caller: Caller) -> Listing:
    x = db.get(Listing, listing_id)
    mine = x is not None and x.owner_id == caller.user_id and x.status != Status.deleted
    if x is None or not (x.status in PUBLIC or mine):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return x


def remove(db: Session, x: Listing) -> None:
    names, x.photos, x.status = list(x.photos), [], Status.deleted
    db.commit()
    delete_photos("market", *names)


def load_own(db: Session, listing_id: int, user: Caller) -> Listing:
    x = load(db, listing_id, user)
    if x.owner_id != user.user_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not_yours")
    if x.status == Status.blocked:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="blocked")
    return x


@router.get("", response_model=sc.Page)
def list_listings(
    caller: AnyCaller,
    db: Db,
    mode: Literal["sale", "rent"] | None = None,
    category: str | None = None,
    condition: str | None = None,
    min_price: Annotated[int | None, Query(ge=0)] = None,
    max_price: Annotated[int | None, Query(ge=0)] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    sort: Literal["new", "cheap", "expensive"] = "new",
    limit: Annotated[int, Query(ge=1, le=50)] = 24,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    where = [Listing.status.in_(PUBLIC)]
    for col, value in (
        (Listing.mode, mode),
        (Listing.category, category),
        (Listing.condition, condition),
    ):
        if value:
            where.append(col == value)
    if min_price is not None:
        where.append(Listing.price_uzs >= min_price)
    if max_price is not None:
        where.append(Listing.price_uzs <= max_price)
    for word in (q or "").lower().split():
        word = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where.append(Listing.search.like(f"%{word}%", escape="\\"))
    order = {
        "new": Listing.id.desc(),
        "cheap": Listing.price_uzs.asc(),
        "expensive": Listing.price_uzs.desc(),
    }[sort]
    total = db.scalar(select(func.count()).select_from(Listing).where(*where))
    rows = db.scalars(select(Listing).where(*where).order_by(order).limit(limit).offset(offset))
    return {"items": [out(x, caller) for x in rows], "total": total}


@router.get("/mine", response_model=list[sc.ListingOut])
def my_listings(user: UserCaller, db: Db):
    rows = db.scalars(
        select(Listing)
        .where(Listing.owner_id == user.user_id, Listing.status != Status.deleted)
        .order_by(Listing.id.desc())
    )
    return [out(x, user) for x in rows]


@router.get("/photos/{name}")
def photo(name: str, db: Db) -> FileResponse:
    # Photos of a blocked listing are hidden with it.
    shown = is_photo_name(name) and db.scalar(
        select(Listing.id)
        .where(cast(Listing.photos, String).contains(name))
        .where(Listing.status.not_in((Status.blocked, Status.deleted)))
    )
    if not shown:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return photo_response("market", name)


@router.post("", response_model=sc.ListingOut, status_code=201)
def create(data: sc.ListingIn, user: UserCaller, db: Db):
    create_limit.check(f"user:{user.user_id}")
    x = Listing(
        **data.model_dump(exclude={"mode"}),
        mode=Mode(data.mode),
        owner_id=user.user_id,
        owner_name=user.username or "",
        price_unit="day" if data.mode == "rent" else "total",
    )
    set_search(x)
    db.add(x)
    db.commit()
    return out(x, user)


@router.get("/{listing_id}", response_model=sc.ListingOut)
def get(listing_id: int, caller: AnyCaller, db: Db):
    return out(load(db, listing_id, caller), caller)


@router.post("/{listing_id}/contact", response_model=sc.ContactOut)
def contact(listing_id: int, caller: AnyCaller, db: Db):
    """The seller's phone and Telegram, also for guests. A POST with a limit,
    so numbers can't be collected by crawling the list."""
    contact_limit.check(f"ip:{caller.ip}")
    x = load(db, listing_id, caller)
    x.contacts_shown += 1
    db.commit()
    return sc.ContactOut(phone=x.phone, telegram=x.telegram)


@router.patch("/{listing_id}", response_model=sc.ListingOut)
def update(listing_id: int, data: sc.ListingPatch, user: UserCaller, db: Db):
    x = load_own(db, listing_id, user)
    for key, value in data.model_dump(exclude_unset=True).items():
        if value is None and key not in ("brand", "size", "phone", "telegram"):
            continue
        setattr(x, key, Status(value) if key == "status" else value)
    if not (x.phone or x.telegram):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="contact_required")
    set_search(x)
    db.commit()
    return out(x, user)


@router.delete("/{listing_id}", status_code=204)
def delete(listing_id: int, user: UserCaller, db: Db) -> None:
    remove(db, load_own(db, listing_id, user))


@router.post("/{listing_id}/photos", response_model=sc.ListingOut)
def add_photo(listing_id: int, file: UploadFile, user: UserCaller, db: Db):
    x = load_own(db, listing_id, user)
    if len(x.photos) >= MAX_PHOTOS:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="too_many_photos")
    x.photos = [*x.photos, save_photo("market", file)]
    db.commit()
    return out(x, user)


@moderation.get("/{listing_id}")
def target(listing_id: int, db: Db) -> dict:
    x = db.get(Listing, listing_id)
    if x is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return {
        "title": x.title,
        "owner_id": x.owner_id,
        "live": x.status in PUBLIC,
        "cleared": x.cleared_by_admin,
    }


@moderation.post("/{listing_id}/{action}")
def moderate(listing_id: int, action: Literal["block", "restore", "delete"], db: Db) -> dict:
    x = db.get(Listing, listing_id)
    if x is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    if action == "block":
        if x.status not in (Status.blocked, Status.deleted):
            x.status_before_block, x.status = x.status.value, Status.blocked
    elif action == "restore":
        if x.status == Status.blocked:
            x.status = Status(x.status_before_block or "closed")
            x.status_before_block = None
        x.cleared_by_admin = True
    else:
        remove(db, x)
    db.commit()
    return {"ok": True}
