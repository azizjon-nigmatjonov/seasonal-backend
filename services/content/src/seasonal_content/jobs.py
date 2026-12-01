import logging
from contextlib import contextmanager

from apscheduler.schedulers.background import BackgroundScheduler
from seasonal_common.db import utcnow
from seasonal_common.settings import get_settings

from . import rules
from .models import database
from .review import review_waiting

log = logging.getLogger("seasonal.content")


def tick() -> None:
    """Once a minute: close debates and complaints, expire alerts."""
    now = utcnow()
    with database.session() as db:
        done = (
            rules.close_debates(db, now),
            rules.expire_alerts(db, now),
            rules.close_complaints(db, now),
        )
        db.commit()
    if any(done):
        log.info("closed debates=%d alerts=%d complaints=%d", *done)


@contextmanager
def scheduler():
    s = get_settings()
    if not s.scheduler_enabled or s.env == "test":
        yield
        return
    sched = BackgroundScheduler(job_defaults={"coalesce": True, "max_instances": 1})
    sched.add_job(tick, "interval", minutes=1)
    sched.add_job(review_waiting, "interval", minutes=1)
    sched.start()
    try:
        yield
    finally:
        sched.shutdown(wait=False)
