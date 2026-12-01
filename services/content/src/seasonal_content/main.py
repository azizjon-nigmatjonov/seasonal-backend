from functools import partial

from seasonal_common.migrate import upgrade
from seasonal_common.service import create_service

from . import guide
from .jobs import scheduler
from .routes import admin, router

app = create_service(
    "content",
    [router, admin, guide.router],
    migrate=partial(upgrade, "seasonal_content"),
    running=scheduler,
)
