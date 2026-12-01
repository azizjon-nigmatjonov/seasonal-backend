"""Build one service's FastAPI app: health check, migrations at start."""

import logging
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, asynccontextmanager, nullcontext

from fastapi import APIRouter, FastAPI

from .settings import get_settings

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


def create_service(
    name: str,
    routers: Sequence[APIRouter],
    *,
    migrate: Callable[[], None] | None = None,
    on_start: Callable[[], None] | None = None,
    running: Callable[[], AbstractContextManager] = nullcontext,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        settings = get_settings()
        settings.check_production()
        if settings.env != "test":
            if migrate:
                migrate()
            if on_start:
                on_start()
        with running():
            yield

    app = FastAPI(
        title=f"Seasonal {name}",
        version="0.1.0",
        lifespan=lifespan,
        # Services are private; the gateway documents the public API.
        docs_url="/docs" if get_settings().env != "production" else None,
        redoc_url=None,
    )

    @app.get("/health", tags=["meta"])
    def health() -> dict[str, str]:
        return {"status": "ok", "service": name}

    for router in routers:
        app.include_router(router)
    return app
