from functools import partial

from seasonal_common.migrate import upgrade
from seasonal_common.service import create_service

from .routes import moderation, router

app = create_service("market", [router, moderation], migrate=partial(upgrade, "seasonal_market"))
