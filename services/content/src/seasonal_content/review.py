"""Send waiting submissions to the agent. Nothing becomes public without it:
if the agent is down, submissions wait and are tried again."""

import logging
import threading
from datetime import timedelta

from seasonal_common.db import utcnow
from sqlalchemy import select

from . import verdict
from .models import Alert, AlertStatus, Article, ArticleStatus, database
from .rules import apply_verdict

log = logging.getLogger("seasonal.content")
_lock = threading.Lock()  # one at a time: no submission is reviewed twice


def review_one(kind: str, item_id: int) -> None:
    model = Article if kind == "article" else Alert
    with _lock, database.session() as db:
        item = db.get(model, item_id)
        if item is None or item.status.value != "pending_agent":
            return
        text, url, resort = item.text, item.source_url, item.resort
        db.commit()  # no open transaction while the model thinks
        try:
            answer = verdict.ask_agent(kind, text, url, resort)
        except Exception as exc:  # down, slow or a malformed answer: wait and retry
            item.review_attempts += 1
            wait = min(2**item.review_attempts, 60)
            item.next_review_at = utcnow() + timedelta(minutes=wait)
            log.warning("agent could not review %s %s: %s", kind, item_id, exc)
        else:
            apply_verdict(item, answer, utcnow())
        db.commit()


def review_waiting() -> None:
    now = utcnow()
    with database.session() as db:
        alerts = db.scalars(
            select(Alert.id).where(
                Alert.status == AlertStatus.pending_agent, Alert.next_review_at <= now
            )
        ).all()
        articles = db.scalars(
            select(Article.id).where(
                Article.status == ArticleStatus.pending_agent, Article.next_review_at <= now
            )
        ).all()
    for i in alerts:  # urgent first
        review_one("alert", i)
    for i in articles:
        review_one("article", i)
