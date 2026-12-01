"""The community rules, as plain functions over the database.

Article    submitted -> agent topic check -> debate (a day) -> published | rejected
Alert      submitted -> agent topic check -> public, unconfirmed -> confirmed -> archived
                                                              \\-> expired
Complaint  opened -> others asked -> upheld (content blocked) | dismissed
Blocked    the owner restores or deletes it

Every function takes ``now`` so the rules can be tested without waiting.
"""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from seasonal_common.settings import get_settings
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (
    CATEGORIES,
    SEVERITIES,
    Alert,
    AlertConfirmation,
    AlertStatus,
    Article,
    ArticleStatus,
    ArticleVote,
    Complaint,
    ComplaintStatus,
    ComplaintVote,
)
from .targets import TargetGone, apply_action
from .verdict import Verdict

# A late-evening alert still gets this long to be seen and confirmed.
MIN_ALERT_LIFE = timedelta(hours=6)


def conflict(code: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=code)


def search_text(*parts: str | None) -> str:
    return " ".join(p for p in parts if p).lower()


def alert_expiry(now: datetime, days_valid: int = 1) -> datetime:
    """The end of the day in Tashkent (of the last day it is valid)."""
    tz = ZoneInfo(get_settings().timezone)
    last_day = now.astimezone(tz).date() + timedelta(days=max(days_valid, 1) - 1)
    end = datetime.combine(last_day, time(23, 59, 59), tz)
    return max(end, now + MIN_ALERT_LIFE)


# --- the agent's topic check -----------------------------------------------------------


def apply_verdict(item: Article | Alert, verdict: Verdict, now: datetime) -> None:
    """The agent only decides whether the text is on topic. People decide the rest."""
    item.agent_reason = verdict.reason[:500]
    item.agent_notes = [n[:200] for n in verdict.concerns[:5]]
    item.title = (verdict.title or item.text)[:160].strip()
    if verdict.language in ("uz", "ru", "en"):
        item.lang = verdict.language
    if verdict.resort and not item.resort:
        item.resort = verdict.resort[:40]
    if isinstance(item, Article):
        item.summary = verdict.summary[:400]
        item.category = verdict.category if verdict.category in CATEGORIES else "other"
        item.search = search_text(item.title, item.summary, item.text)
        if verdict.on_topic:
            item.status = ArticleStatus.debate
            item.debate_ends_at = now + timedelta(hours=get_settings().article_debate_hours)
        else:
            item.status = ArticleStatus.off_topic
    else:
        item.severity = verdict.severity if verdict.severity in SEVERITIES else "warning"
        if verdict.on_topic:
            item.status = AlertStatus.unconfirmed
            item.expires_at = alert_expiry(now, min(verdict.days_valid, 3))
        else:
            item.status = AlertStatus.off_topic


# --- articles --------------------------------------------------------------------------


def vote_article(db: Session, article: Article, user_id: int, approve: bool, now: datetime) -> None:
    if article.status != ArticleStatus.debate or article.debate_ends_at <= now:
        raise conflict("debate_closed")
    if article.author_id == user_id:
        raise conflict("own_content")
    mine = next((v for v in article.votes if v.user_id == user_id), None)
    if mine:
        mine.approve = approve  # people may change their mind while it is open
    else:
        article.votes.append(ArticleVote(user_id=user_id, approve=approve))


def close_debates(db: Session, now: datetime) -> int:
    """A debate that ran its day: published if enough people approve and
    approvals win, otherwise rejected."""
    due = db.scalars(
        select(Article).where(Article.status == ArticleStatus.debate, Article.debate_ends_at <= now)
    ).all()
    need = get_settings().article_min_approvals
    for a in due:
        if a.approvals >= need and a.approvals > a.rejections:
            a.status, a.published_at = ArticleStatus.published, now
        else:
            a.status = ArticleStatus.rejected
    return len(due)


# --- alerts ----------------------------------------------------------------------------


def confirm_alert(db: Session, alert: Alert, user_id: int, now: datetime) -> None:
    live = alert.status in (AlertStatus.unconfirmed, AlertStatus.confirmed)
    if not live or alert.expires_at <= now:
        raise conflict("alert_over")
    if alert.author_id == user_id:
        raise conflict("own_content")
    if any(c.user_id == user_id for c in alert.confirmations):
        return
    alert.confirmations.append(AlertConfirmation(user_id=user_id))
    if len(alert.confirmations) >= get_settings().alert_confirmations:
        alert.status = AlertStatus.confirmed


def expire_alerts(db: Session, now: datetime) -> int:
    due = db.scalars(
        select(Alert).where(
            Alert.status.in_([AlertStatus.unconfirmed, AlertStatus.confirmed]),
            Alert.expires_at <= now,
        )
    ).all()
    for a in due:
        confirmed = a.status == AlertStatus.confirmed
        a.status = AlertStatus.archived if confirmed else AlertStatus.expired
    return len(due)


# --- complaints ------------------------------------------------------------------------


def vote_complaint(
    db: Session, c: Complaint, user_id: int, support: bool, now: datetime, *, owner_id: int | None
) -> None:
    if c.status != ComplaintStatus.open or c.closes_at <= now:
        raise conflict("complaint_closed")
    if owner_id is not None and owner_id == user_id:
        raise conflict("own_content")
    mine = next((v for v in c.votes if v.user_id == user_id), None)
    if mine:
        mine.support = support
    else:
        c.votes.append(ComplaintVote(user_id=user_id, support=support))
    settle_complaint(db, c, now)


def settle_complaint(db: Session, c: Complaint, now: datetime) -> None:
    """Five supporters (and more than oppose it) block the content at once."""
    if c.supporters >= get_settings().complaint_supporters and c.supporters > c.opponents:
        c.status, c.closed_at = ComplaintStatus.upheld, now
        c.applied = False
        push_block(db, c)
    elif c.closes_at <= now:
        c.status, c.closed_at = ComplaintStatus.dismissed, now


def push_block(db: Session, c: Complaint) -> None:
    try:
        c.applied = apply_action(db, c.target_type, c.target_id, "block")
    except TargetGone:
        c.applied, c.resolution = True, "deleted"


def close_complaints(db: Session, now: datetime) -> int:
    due = db.scalars(
        select(Complaint).where(
            Complaint.status == ComplaintStatus.open, Complaint.closes_at <= now
        )
    ).all()
    for c in due:
        settle_complaint(db, c, now)
    # A block another service could not take yet.
    for c in db.scalars(
        select(Complaint).where(
            Complaint.status == ComplaintStatus.upheld,
            Complaint.applied.is_(False),
            Complaint.resolution.is_(None),
        )
    ):
        push_block(db, c)
    return len(due)
