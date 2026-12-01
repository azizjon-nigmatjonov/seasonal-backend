import logging
from functools import partial

from seasonal_common.migrate import upgrade
from seasonal_common.service import create_service
from seasonal_common.settings import get_settings
from sqlalchemy import select

from .models import Role, User, database
from .routes import internal, router
from .security import hash_password, hash_recovery_code, new_recovery_code

log = logging.getLogger("seasonal.identity")


def seed_admin() -> None:
    """The first admin, from ADMIN_USERNAME / ADMIN_PASSWORD."""
    s = get_settings()
    if not (s.admin_username and s.admin_password):
        return
    with database.session() as db:
        if db.scalar(select(User.id).where(User.username_key == s.admin_username.lower())):
            return
        db.add(
            User(
                username=s.admin_username,
                username_key=s.admin_username.lower(),
                password_hash=hash_password(s.admin_password),
                recovery_hash=hash_recovery_code(new_recovery_code()),
                role=Role.admin,
            )
        )
        db.commit()
        log.info("created admin account %s", s.admin_username)


app = create_service(
    "identity",
    [router, internal],
    migrate=partial(upgrade, "seasonal_identity"),
    on_start=seed_admin,
)
