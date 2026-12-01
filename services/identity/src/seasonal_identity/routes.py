"""Accounts. The gateway turns ``X-Session-Token`` into the session cookie."""

from datetime import timedelta
from typing import Annotated

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse
from seasonal_common.caller import AdminCaller, AnyCaller, InternalOnly, UserCaller
from seasonal_common.db import utcnow
from seasonal_common.limits import RateLimiter
from seasonal_common.photos import delete_photos, photo_response, save_photo
from sqlalchemy import delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import schemas as sc
from .emails import send_link
from .models import AuthToken, TokenKind, User, database
from .security import (
    burn_password_check,
    hash_link_token,
    hash_password,
    hash_recovery_code,
    new_link_token,
    new_recovery_code,
    same_hash,
    session_token,
    verify_password,
)

Db = Annotated[Session, Depends(database.get)]

router = APIRouter(prefix="/auth", tags=["auth"])
internal = APIRouter(prefix="/internal", tags=["internal"], dependencies=[InternalOnly])

login_limit = RateLimiter(10, 300)
# A group at the resort, or a whole mobile network, shares one IP: strict per
# device, loose per IP.
register_limit = RateLimiter(40, 3600)
register_device_limit = RateLimiter(3, 3600)
recover_limit = RateLimiter(5, 900)
email_limit = RateLimiter(5, 900)
photo_limit = RateLimiter(20, 3600)

PHOTO_SIDE = 512

TTL = {TokenKind.verify_email: timedelta(days=2), TokenKind.reset_password: timedelta(hours=1)}


def profile(user: User) -> dict:
    return {
        "phone": user.phone,
        "telegram": user.telegram,
        "photo": f"/api/auth/photos/{user.photo}" if user.photo else None,
        "ski_years": user.ski_years,
        "snowboard_years": user.snowboard_years,
        "hobbies": user.hobbies,
    }


def out(user: User) -> sc.UserOut:
    return sc.UserOut(
        id=user.id,
        username=user.username,
        role=user.role,
        locale=user.locale,
        has_email=user.email is not None,
        email_verified=user.email_verified_at is not None,
        **profile(user),
    )


def sign_in(response: Response, user: User) -> None:
    response.headers["X-Session-Token"] = session_token(user.id, user.session_version)


def by_username(db: Session, username: str) -> User | None:
    return db.scalar(select(User).where(User.username_key == username.strip().lower()))


def current(db: Session, caller: UserCaller) -> User:
    user = db.get(User, caller.user_id)
    if user is None or user.is_blocked:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="not_authenticated")
    return user


def confirm_password(user: User, password: str) -> None:
    login_limit.check(f"confirm:{user.id}")
    if not verify_password(password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid_credentials")


def issue(db: Session, user: User, kind: TokenKind, email: str | None = None) -> str:
    db.execute(
        delete(AuthToken).where(
            AuthToken.user_id == user.id, AuthToken.kind == kind, AuthToken.used_at.is_(None)
        )
    )
    raw, digest = new_link_token()
    db.add(
        AuthToken(
            user_id=user.id,
            kind=kind,
            token_hash=digest,
            email=email,
            expires_at=utcnow() + TTL[kind],
        )
    )
    return raw


def consume(db: Session, raw: str, kind: TokenKind) -> tuple[User, AuthToken]:
    tok = db.scalar(
        select(AuthToken).where(
            AuthToken.token_hash == hash_link_token(raw), AuthToken.kind == kind
        )
    )
    user = db.get(User, tok.user_id) if tok else None
    if not tok or not user or tok.used_at or tok.expires_at < utcnow():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="invalid_or_expired_token")
    tok.used_at = utcnow()
    return user, tok


def change_password(user: User, password: str) -> None:
    user.password_hash = hash_password(password)
    user.session_version += 1  # signs out every other device


@router.post("/register", response_model=sc.RegisteredOut, status_code=201)
def register(data: sc.RegisterIn, caller: AnyCaller, response: Response, db: Db):
    register_limit.check(f"register:{caller.ip}")
    code = new_recovery_code()
    user = User(
        username=data.username,
        username_key=data.username.lower(),
        password_hash=hash_password(data.password),
        recovery_hash=hash_recovery_code(code),
        locale=data.locale,
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, detail="username_taken") from None
    if caller.device_id:  # a taken name above is not counted
        register_device_limit.check(f"register:{caller.device_id}")
    db.commit()
    sign_in(response, user)
    return sc.RegisteredOut(user=out(user), recovery_code=code)


@router.post("/login", response_model=sc.UserOut)
def login(data: sc.LoginIn, caller: AnyCaller, response: Response, db: Db):
    login_limit.check(f"login:{caller.ip}:{data.username.strip().lower()}")
    user = by_username(db, data.username)
    if user is None:
        burn_password_check()
    if user is None or not verify_password(data.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid_credentials")
    if user.is_blocked:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="account_blocked")
    sign_in(response, user)
    return out(user)


@router.post("/logout", response_model=sc.OkOut)
def logout(response: Response):
    response.headers["X-Session-Clear"] = "1"
    return sc.OkOut()


@router.get("/me", response_model=sc.UserOut | None)
def me(caller: AnyCaller, db: Db):
    """null: a guest."""
    return out(current(db, caller)) if caller.user_id else None


@router.put("/profile", response_model=sc.UserOut)
def set_profile(data: sc.ProfileIn, caller: UserCaller, db: Db):
    user = current(db, caller)
    for key, value in data.model_dump().items():
        setattr(user, key, value.strip() or None if isinstance(value, str) else value)
    db.commit()
    return out(user)


@router.get("/photos/{name}")
def photo(name: str, caller: UserCaller, db: Db) -> FileResponse:
    """For people with an account. Names can't be guessed, and shared caches don't keep it."""
    if not db.scalar(select(User.id).where(User.photo == name, User.is_blocked.is_(False))):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return photo_response("identity", name, "private, max-age=600")


def replace_photo(db: Session, user: User, name: str | None) -> sc.UserOut:
    old, user.photo = user.photo, name
    db.commit()
    delete_photos("identity", old)
    return out(user)


@router.post("/photo", response_model=sc.UserOut)
def set_photo(file: UploadFile, caller: UserCaller, db: Db):
    user = current(db, caller)
    photo_limit.check(f"photo:{user.id}")
    return replace_photo(db, user, save_photo("identity", file, PHOTO_SIDE))


@router.delete("/photo", response_model=sc.UserOut)
def remove_photo(caller: UserCaller, db: Db):
    return replace_photo(db, current(db, caller), None)


@router.post("/recover", response_model=sc.RegisteredOut)
def recover(data: sc.RecoverIn, caller: AnyCaller, response: Response, db: Db):
    """Username + recovery code sets a new password. The code works once:
    the answer carries the next one."""
    recover_limit.check(f"recover:{caller.ip}")
    recover_limit.check(f"recover:{data.username.strip().lower()}")
    user = by_username(db, data.username)
    given = hash_recovery_code(data.recovery_code)
    if user is None or user.is_blocked or not same_hash(given, user.recovery_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="invalid_recovery")
    code = new_recovery_code()
    user.recovery_hash = hash_recovery_code(code)
    change_password(user, data.new_password)
    db.commit()
    sign_in(response, user)
    return sc.RegisteredOut(user=out(user), recovery_code=code)


@router.post("/recovery-code", response_model=sc.RegisteredOut)
def replace_recovery_code(data: sc.PasswordIn, caller: UserCaller, db: Db):
    user = current(db, caller)
    confirm_password(user, data.password)
    code = new_recovery_code()
    user.recovery_hash = hash_recovery_code(code)
    db.commit()
    return sc.RegisteredOut(user=out(user), recovery_code=code)


@router.post("/email", response_model=sc.UserOut)
def set_email(data: sc.EmailIn, caller: UserCaller, db: Db, bg: BackgroundTasks):
    """Optional: lets the user get a reset link later. Asks for the password,
    so a stolen session can't take the account over."""
    user = current(db, caller)
    confirm_password(user, data.password)
    email_limit.check(f"verify:{user.id}")
    email = data.email.lower()
    taken = db.scalar(select(User.id).where(User.email == email, User.id != user.id))
    if taken:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="email_taken")
    user.email, user.email_verified_at = email, None
    raw = issue(db, user, TokenKind.verify_email, email)
    db.commit()
    bg.add_task(send_link, "verify", email, user.locale, user.username, f"/verify?token={raw}")
    return out(user)


@router.post("/email/verify", response_model=sc.OkOut)
def verify_email(data: sc.TokenIn, db: Db):
    user, tok = consume(db, data.token, TokenKind.verify_email)
    if user.email != tok.email:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="invalid_or_expired_token")
    user.email_verified_at = utcnow()
    db.commit()
    return sc.OkOut()


@router.post("/forgot", response_model=sc.OkOut)
def forgot(data: sc.ForgotIn, caller: AnyCaller, db: Db, bg: BackgroundTasks):
    """Always ok, so it can't be used to find accounts."""
    ident = data.identifier.strip().lower()
    email_limit.check(f"forgot:{caller.ip}")
    email_limit.check(f"forgot:{ident}")
    user = db.scalar(select(User).where(or_(User.username_key == ident, User.email == ident)))
    if user and user.email and user.email_verified_at and not user.is_blocked:
        raw = issue(db, user, TokenKind.reset_password)
        db.commit()
        bg.add_task(
            send_link,
            "reset",
            user.email,
            user.locale,
            user.username,
            f"/reset?token={raw}",
        )
    return sc.OkOut()


@router.post("/reset", response_model=sc.UserOut)
def reset(data: sc.ResetIn, response: Response, db: Db):
    user, _ = consume(db, data.token, TokenKind.reset_password)
    if user.is_blocked:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="account_blocked")
    change_password(user, data.new_password)
    db.commit()
    sign_in(response, user)
    return out(user)


@router.post("/users/{user_id}/block", response_model=sc.OkOut)
def block_user(user_id: int, blocked: bool, admin: AdminCaller, db: Db):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    if user.id == admin.user_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="cannot_block_yourself")
    user.is_blocked = blocked
    user.session_version += 1
    db.commit()
    return sc.OkOut()


@internal.post("/profiles", response_model=list[sc.ProfileOut])
def profiles(data: sc.IdsIn, db: Db):
    rows = db.scalars(select(User).where(User.id.in_(data.ids), User.is_blocked.is_(False)))
    return [{"id": u.id, **profile(u)} for u in rows]


@internal.get("/users/{user_id}/session")
def session_info(user_id: int, db: Db) -> dict:
    """What the gateway needs to trust a session token."""
    user = db.get(User, user_id)
    if user is None or user.is_blocked:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return {"username": user.username, "role": user.role, "sv": user.session_version}
