from functools import partial

from seasonal_common.migrate import upgrade
from seasonal_common.service import create_service

from .notices import notifications
from .routes import instructors, moderation
from .trips import trips

app = create_service(
    "community",
    [instructors, trips, notifications, moderation],
    migrate=partial(upgrade, "seasonal_community"),
)
