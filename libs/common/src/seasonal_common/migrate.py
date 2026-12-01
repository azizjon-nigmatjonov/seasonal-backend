"""Alembic for a service, run from code.

Each service keeps ``migrations/versions``; its ``env.py`` is one call to ``run_env``.

    python -m seasonal_common.migrate revision seasonal_market "add listings"
    python -m seasonal_common.migrate upgrade seasonal_market
"""

import importlib
import sys
from pathlib import Path

from alembic import command, context
from alembic.config import Config
from sqlalchemy import MetaData

from .db import Database, UTCDateTime


def _config(package: str) -> Config:
    module = importlib.import_module(package)
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(module.__file__).parent / "migrations"))
    return cfg


def upgrade(package: str) -> None:
    command.upgrade(_config(package), "head")


def run_env(database: Database, metadata: MetaData) -> None:
    def render_item(type_, obj, _ctx):
        if type_ == "type" and isinstance(obj, UTCDateTime):
            return "sa.DateTime(timezone=True)"
        return False

    with database.engine.connect() as conn:
        context.configure(
            connection=conn, target_metadata=metadata, render_as_batch=True, render_item=render_item
        )
        with context.begin_transaction():
            context.run_migrations()


if __name__ == "__main__":
    action, pkg, *rest = sys.argv[1:]
    if action == "revision":
        command.revision(_config(pkg), message=rest[0] if rest else "change", autogenerate=True)
    elif action == "upgrade":
        upgrade(pkg)
    else:
        raise SystemExit("usage: revision|upgrade <package> [message]")
