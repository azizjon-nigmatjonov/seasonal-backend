"""Content people can complain about, wherever it lives."""

from dataclasses import dataclass

import httpx
from seasonal_common.settings import get_settings
from seasonal_common.siblings import ServiceDown, call
from sqlalchemy.orm import Session

from .models import Alert, AlertStatus, Article, ArticleStatus, Comment

TARGET_TYPES = ("article", "alert", "comment", "listing", "instructor", "meetup", "review")
_REMOTE = {
    "listing": "market_url",
    "instructor": "community_url",
    "meetup": "community_url",
    "review": "community_url",
}


class TargetGone(RuntimeError):
    pass


@dataclass
class Target:
    title: str
    owner_id: int | None
    live: bool
    cleared: bool = False


def _remote(kind: str) -> str:
    return f"{getattr(get_settings(), _REMOTE[kind])}/internal/moderation/{kind}"


def load_target(db: Session, kind: str, target_id: int) -> Target | None:
    if kind in _REMOTE:
        try:
            data = call("GET", f"{_remote(kind)}/{target_id}")
        except httpx.HTTPStatusError:
            return None
        return Target(**data)
    if kind == "article":
        a = db.get(Article, target_id)
        live = a and a.status in (ArticleStatus.debate, ArticleStatus.published)
        return Target(a.title, a.author_id, bool(live), a.cleared_by_admin) if a else None
    if kind == "alert":
        a = db.get(Alert, target_id)
        live = a and a.status in (AlertStatus.unconfirmed, AlertStatus.confirmed)
        return Target(a.title, a.author_id, bool(live), a.cleared_by_admin) if a else None
    c = db.get(Comment, target_id)
    if c is None:
        return None
    return Target(c.body[:120], c.user_id, not (c.blocked or c.deleted), c.cleared_by_admin)


def apply_action(db: Session, kind: str, target_id: int, action: str) -> bool:
    """``block`` | ``restore`` | ``delete``. False: try again later."""
    if kind in _REMOTE:
        try:
            call("POST", f"{_remote(kind)}/{target_id}/{action}")
        except ServiceDown:
            return False
        except httpx.HTTPStatusError as exc:
            raise TargetGone from exc
        return True
    if kind == "comment":
        c = db.get(Comment, target_id)
        if c is None:
            raise TargetGone
        c.blocked = action == "block"
        c.deleted = action == "delete"
        c.cleared_by_admin = c.cleared_by_admin or action == "restore"
        return True
    model, states = (Article, ArticleStatus) if kind == "article" else (Alert, AlertStatus)
    item = db.get(model, target_id)
    if item is None:
        raise TargetGone
    if action == "block":
        if item.status != states.blocked:
            item.status_before_block = item.status.value
            item.status = states.blocked
    elif action == "restore":
        item.status = states(item.status_before_block or states.deleted)
        item.status_before_block = None
        item.cleared_by_admin = True
    else:
        item.status = states.deleted
    return True
