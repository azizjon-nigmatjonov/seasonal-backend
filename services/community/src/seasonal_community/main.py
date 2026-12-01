from functools import partial

from seasonal_common.migrate import upgrade
from seasonal_common.service import create_service

from .routes import instructors, meetups, moderation

app = create_service(
    "community",
    [instructors, meetups, moderation],
    migrate=partial(upgrade, "seasonal_community"),
)
