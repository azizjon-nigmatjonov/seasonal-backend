from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from seasonal_common.caller import AdminCaller, AnyCaller, Caller, InternalOnly, UserCaller
from seasonal_common.db import utcnow
from seasonal_common.limits import RateLimiter
from seasonal_common.settings import get_settings
from seasonal_common.siblings import ServiceDown
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import rules
from . import schemas as sc
from .models import (
    Alert,
    AlertStatus,
    Article,
    ArticleStatus,
    Comment,
    Complaint,
    ComplaintStatus,
    ComplaintVote,
    database,
)
from .review import review_one
from .targets import TargetGone, apply_action, load_target

Db = Annotated[Session, Depends(database.get)]
Limit = Annotated[int, Query(ge=1, le=50)]
Offset = Annotated[int, Query(ge=0)]

router = APIRouter(tags=["content"], dependencies=[InternalOnly])
admin = APIRouter(prefix="/admin", tags=["admin"], dependencies=[InternalOnly])

submit_limit = RateLimiter(5, 3600)
comment_limit = RateLimiter(20, 3600)
complaint_limit = RateLimiter(10, 86400)


def not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")


def like(q: str) -> str:
    q = q.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{q}%"


def article_card(a: Article) -> dict:
    return {
        "id": a.id,
        "title": a.title,
        "summary": a.summary,
        "category": a.category,
        "lang": a.lang,
        "resort": a.resort,
        "author": a.author_name,
        "status": a.status.value,
        "approvals": a.approvals,
        "rejections": a.rejections,
        "needed": get_settings().article_min_approvals,
        "debate_ends_at": a.debate_ends_at,
        "published_at": a.published_at,
        "created_at": a.created_at,
    }


def alert_out(a: Alert, caller: Caller) -> sc.AlertOut:
    return sc.AlertOut(
        id=a.id,
        title=a.title,
        text=a.text,
        severity=a.severity,
        lang=a.lang,
        resort=a.resort,
        author=a.author_name,
        status=a.status.value,
        confirmations=len(a.confirmations),
        needed=get_settings().alert_confirmations,
        confirmed_by_me=any(c.user_id == caller.user_id for c in a.confirmations),
        expires_at=a.expires_at,
        created_at=a.created_at,
    )


def complaint_out(c: Complaint, caller: Caller) -> sc.ComplaintOut:
    mine = next((v.support for v in c.votes if v.user_id == caller.user_id), None)
    return sc.ComplaintOut(
        id=c.id,
        target_type=c.target_type,
        target_id=c.target_id,
        target_title=c.target_title,
        reason=c.reason,
        status=c.status.value,
        supporters=c.supporters,
        opponents=c.opponents,
        needed=get_settings().complaint_supporters,
        my_vote=mine,
        resolution=c.resolution,
        closes_at=c.closes_at,
        created_at=c.created_at,
    )


# --- sending info ----------------------------------------------------------------------


@router.post("/submissions", response_model=sc.SubmissionOut, status_code=202)
def submit(data: sc.SubmissionIn, caller: AnyCaller, db: Db, bg: BackgroundTasks):
    """Anyone may send info, also without an account. The agent reads it next."""
    submit_limit.check(f"ip:{caller.ip}", max_hits=20)
    submit_limit.check(f"who:{caller.user_id or caller.device_id or caller.ip}")
    model = Article if data.kind == "article" else Alert
    item = model(
        text=data.text,
        source_url=str(data.source_url) if data.source_url else None,
        resort=data.resort,
        author_id=caller.user_id,
        author_name=caller.username,
        device_id=caller.device_id,
    )
    db.add(item)
    db.commit()
    bg.add_task(review_one, data.kind, item.id)
    return sc.SubmissionOut(
        kind=data.kind, id=item.id, status=item.status.value, tracking=item.tracking
    )


@router.get("/submissions/{kind}/{tracking}", response_model=sc.SubmissionOut)
def submission_status(kind: Literal["article", "alert"], tracking: str, db: Db):
    model = Article if kind == "article" else Alert
    item = db.scalar(select(model).where(model.tracking == tracking))
    if item is None:
        raise not_found()
    return sc.SubmissionOut(
        kind=kind,
        id=item.id,
        status=item.status.value,
        tracking=tracking,
        reason=item.agent_reason if item.status.value == "off_topic" else None,
    )


# --- articles --------------------------------------------------------------------------


@router.get("/articles", response_model=sc.Page[sc.ArticleCard])
def list_articles(
    db: Db,
    category: str | None = None,
    lang: str | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    limit: Limit = 20,
    offset: Offset = 0,
):
    where = [Article.status == ArticleStatus.published]
    if category:
        where.append(Article.category == category)
    if lang:
        where.append(Article.lang == lang)
    if q:
        where.append(Article.search.like(like(q), escape="\\"))
    total = db.scalar(select(func.count()).select_from(Article).where(*where))
    rows = db.scalars(
        select(Article)
        .where(*where)
        .order_by(Article.published_at.desc(), Article.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return {"items": [article_card(a) for a in rows], "total": total}


@router.get("/articles/similar", response_model=list[sc.ArticleCard])
def similar_articles(
    db: Db, q: Annotated[str, Query(min_length=3, max_length=400)], limit: Limit = 5
):
    """Articles and debates that share words with ``q``: is this already here?"""
    words = {w for w in "".join(c if c.isalnum() else " " for c in q.lower()).split() if len(w) > 3}
    rows = db.scalars(
        select(Article)
        .where(Article.status.in_([ArticleStatus.published, ArticleStatus.debate]))
        .order_by(Article.id.desc())
        .limit(500)
    ).all()
    scored = [(sum(w in a.search for w in words), a) for a in rows]
    best = sorted((s for s in scored if s[0]), key=lambda s: -s[0])[:limit]
    return [article_card(a) for _, a in best]


@router.get("/debates", response_model=list[sc.ArticleOut])
def list_debates(caller: AnyCaller, db: Db, limit: Limit = 20):
    rows = db.scalars(
        select(Article)
        .where(Article.status == ArticleStatus.debate, Article.debate_ends_at > utcnow())
        .order_by(Article.debate_ends_at)
        .limit(limit)
    )
    return [article_out(a, caller) for a in rows]


def article_out(a: Article, caller: Caller) -> sc.ArticleOut:
    mine = next((v for v in a.votes if v.user_id == caller.user_id), None)
    return sc.ArticleOut(
        **article_card(a),
        text=a.text,
        source_url=a.source_url,
        agent_notes=a.agent_notes,
        my_vote=None if mine is None else ("approve" if mine.approve else "reject"),
    )


def visible_article(db: Session, article_id: int) -> Article:
    a = db.get(Article, article_id)
    if a is None or a.status not in (
        ArticleStatus.debate,
        ArticleStatus.published,
        ArticleStatus.rejected,
    ):
        raise not_found()
    return a


@router.get("/articles/{article_id}", response_model=sc.ArticleOut)
def get_article(article_id: int, caller: AnyCaller, db: Db):
    return article_out(visible_article(db, article_id), caller)


@router.post("/articles/{article_id}/vote", response_model=sc.ArticleOut)
def vote(article_id: int, data: sc.VoteIn, user: UserCaller, db: Db):
    a = visible_article(db, article_id)
    rules.vote_article(db, a, user.user_id, data.value == "approve", utcnow())
    db.commit()
    return article_out(a, user)


@router.get("/articles/{article_id}/comments", response_model=list[sc.CommentOut])
def list_comments(article_id: int, db: Db, limit: Limit = 50):
    visible_article(db, article_id)
    rows = db.scalars(
        select(Comment)
        .where(
            Comment.article_id == article_id,
            Comment.blocked.is_(False),
            Comment.deleted.is_(False),
        )
        .order_by(Comment.id)
        .limit(limit)
    )
    return [sc.CommentOut.model_validate(c, from_attributes=True) for c in rows]


@router.post("/articles/{article_id}/comments", response_model=sc.CommentOut, status_code=201)
def add_comment(article_id: int, data: sc.CommentIn, user: UserCaller, db: Db):
    comment_limit.check(f"user:{user.user_id}")
    visible_article(db, article_id)
    c = Comment(
        article_id=article_id,
        user_id=user.user_id,
        username=user.username or "",
        body=data.body.strip(),
    )
    db.add(c)
    db.commit()
    return sc.CommentOut.model_validate(c, from_attributes=True)


# --- urgent alerts ---------------------------------------------------------------------


@router.get("/alerts", response_model=list[sc.AlertOut])
def list_alerts(
    caller: AnyCaller, db: Db, resort: str | None = None, history: bool = False, limit: Limit = 20
):
    """What is live now; ``history`` gives past alerts that were confirmed."""
    if history:
        where = [Alert.status == AlertStatus.archived]
    else:
        where = [
            Alert.status.in_([AlertStatus.unconfirmed, AlertStatus.confirmed]),
            Alert.expires_at > utcnow(),
        ]
    if resort:
        where.append(Alert.resort == resort)
    rows = db.scalars(select(Alert).where(*where).order_by(Alert.created_at.desc()).limit(limit))
    return [alert_out(a, caller) for a in rows]


@router.post("/alerts/{alert_id}/confirm", response_model=sc.AlertOut)
def confirm(alert_id: int, user: UserCaller, db: Db):
    a = db.get(Alert, alert_id)
    if a is None:
        raise not_found()
    rules.confirm_alert(db, a, user.user_id, utcnow())
    db.commit()
    return alert_out(a, user)


@router.get("/news")
def news(caller: AnyCaller, db: Db, limit: Limit = 20) -> dict:
    """The news page: live alerts first, then approved news and events."""
    rows = db.scalars(
        select(Article)
        .where(Article.status == ArticleStatus.published, Article.category.in_(["news", "event"]))
        .order_by(Article.published_at.desc())
        .limit(limit)
    )
    return {
        "alerts": [a.model_dump(mode="json") for a in list_alerts(caller, db)],
        "articles": [sc.ArticleCard(**article_card(a)).model_dump(mode="json") for a in rows],
    }


# --- complaints ------------------------------------------------------------------------


@router.get("/complaints", response_model=list[sc.ComplaintOut])
def list_complaints(caller: AnyCaller, db: Db, limit: Limit = 20):
    """Open questions: "do you support this complaint?" """
    rows = db.scalars(
        select(Complaint)
        .where(Complaint.status == ComplaintStatus.open, Complaint.closes_at > utcnow())
        .order_by(Complaint.closes_at)
        .limit(limit)
    )
    return [complaint_out(c, caller) for c in rows]


@router.post("/complaints", response_model=sc.ComplaintOut, status_code=201)
def complain(data: sc.ComplaintIn, user: UserCaller, db: Db):
    """Opens the question, with the complainer as the first supporter. If it
    is already open, this is a vote for it."""
    complaint_limit.check(f"user:{user.user_id}")
    target = _target(db, data.target_type, data.target_id)
    if target is None or not target.live:
        raise not_found()
    if target.cleared:
        raise rules.conflict("reviewed_by_admin")
    if target.owner_id == user.user_id:
        raise rules.conflict("own_content")
    now = utcnow()
    c = db.scalar(
        select(Complaint).where(
            Complaint.target_type == data.target_type,
            Complaint.target_id == data.target_id,
            Complaint.status == ComplaintStatus.open,
            Complaint.closes_at > now,
        )
    )
    if c is None:
        c = Complaint(
            target_type=data.target_type,
            target_id=data.target_id,
            target_title=target.title[:200],
            reason=data.reason.strip(),
            opened_by=user.user_id,
            created_at=now,
            closes_at=now + timedelta(hours=get_settings().complaint_vote_hours),
            votes=[ComplaintVote(user_id=user.user_id, support=True)],
        )
        db.add(c)
        db.flush()
        rules.settle_complaint(db, c, now)
    else:
        rules.vote_complaint(db, c, user.user_id, True, now, owner_id=target.owner_id)
    db.commit()
    return complaint_out(c, user)


@router.post("/complaints/{complaint_id}/vote", response_model=sc.ComplaintOut)
def vote_complaint(complaint_id: int, data: sc.ComplaintVoteIn, user: UserCaller, db: Db):
    c = db.get(Complaint, complaint_id)
    if c is None:
        raise not_found()
    target = _target(db, c.target_type, c.target_id)
    owner = target.owner_id if target else None
    rules.vote_complaint(db, c, user.user_id, data.support, utcnow(), owner_id=owner)
    db.commit()
    return complaint_out(c, user)


def _target(db: Session, kind: str, target_id: int):
    try:
        return load_target(db, kind, target_id)
    except ServiceDown as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="try_again_later") from exc


# --- the owner -------------------------------------------------------------------------


@admin.get("/blocked", response_model=list[sc.ComplaintOut])
def blocked(user: AdminCaller, db: Db):
    """Blocked by the community and waiting for the owner's decision."""
    rows = db.scalars(
        select(Complaint)
        .where(Complaint.status == ComplaintStatus.upheld, Complaint.resolution.is_(None))
        .order_by(Complaint.closed_at.desc())
    )
    return [complaint_out(c, user) for c in rows]


@admin.post("/blocked/{complaint_id}/{decision}", response_model=sc.ComplaintOut)
def decide(complaint_id: int, decision: Literal["restore", "delete"], user: AdminCaller, db: Db):
    c = db.get(Complaint, complaint_id)
    if c is None or c.status != ComplaintStatus.upheld or c.resolution is not None:
        raise not_found()
    try:
        if not apply_action(db, c.target_type, c.target_id, decision):
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="try_again_later")
    except TargetGone:
        pass
    c.applied = True
    c.resolution = "restored" if decision == "restore" else "deleted"
    db.commit()
    return complaint_out(c, user)


@admin.get("/waiting")
def waiting(user: AdminCaller, db: Db) -> list[dict]:
    """Submissions the agent has not been able to read yet."""
    out = []
    for kind, model in (("alert", Alert), ("article", Article)):
        for i in db.scalars(select(model).where(model.status == "pending_agent")):
            out.append(
                {"kind": kind, "id": i.id, "text": i.text[:300], "attempts": i.review_attempts}
            )
    return out
