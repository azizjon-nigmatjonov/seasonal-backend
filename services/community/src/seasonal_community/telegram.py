"""Connecting an account to a Telegram chat."""

import hashlib
import secrets
from datetime import timedelta

from fastapi import APIRouter
from seasonal_common.caller import InternalOnly, UserCaller
from seasonal_common.db import utcnow
from seasonal_common.limits import RateLimiter
from sqlalchemy import delete
from sqlalchemy.orm import Session

from . import schemas as sc
from . import telegram_bot
from .models import TelegramCode, TelegramLink, TelegramRequest
from .profiles import fetch_session
from .routes import Db, error

VALID = timedelta(minutes=20)
link_limit = RateLimiter(60, 3600)

telegram = APIRouter(prefix="/telegram", tags=["telegram"], dependencies=[InternalOnly])


def hashed(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def forget(db: Session, user_id: int) -> None:
    db.execute(delete(TelegramLink).where(TelegramLink.user_id == user_id))
    db.execute(delete(TelegramRequest).where(TelegramRequest.owner_id == user_id))


@telegram.get("", response_model=sc.TelegramOut)
def status(user: UserCaller, db: Db):
    linked = db.get(TelegramLink, user.user_id) is not None
    return sc.TelegramOut(bot=telegram_bot.bot.name, linked=linked)


@telegram.post("/link", response_model=sc.TelegramLinkOut)
def link(data: sc.TelegramLinkIn, user: UserCaller, db: Db):
    """An address that opens the bot and tells it who came."""
    if telegram_bot.bot.name is None:
        raise error(503, "service_unavailable")
    link_limit.check(f"user:{user.user_id}")
    if (account := fetch_session(user.user_id)) is None:
        raise error(401, "not_authenticated")
    code = secrets.token_urlsafe(24)
    db.execute(delete(TelegramCode).where(TelegramCode.expires_at < utcnow()))
    db.add(
        TelegramCode(
            code_hash=hashed(code),
            user_id=user.user_id,
            sv=account["sv"],
            lang=data.lang,
            expires_at=utcnow() + VALID,
        )
    )
    db.commit()
    return sc.TelegramLinkOut(url=f"https://t.me/{telegram_bot.bot.name}?start={code}")


@telegram.delete("", status_code=204)
def unlink(user: UserCaller, db: Db) -> None:
    db.execute(delete(TelegramCode).where(TelegramCode.user_id == user.user_id))
    forget(db, user.user_id)
    db.commit()
