from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from seasonal_common.settings import get_settings

from .graph import graphql
from .proxy import router
from .session import is_agent, is_edge


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_settings().check_production()
    async with httpx.AsyncClient(timeout=20) as http:
        app.state.http = http
        yield


app = FastAPI(
    title="Seasonal gateway",
    version="0.1.0",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


@app.middleware("http")
async def only_the_website(request: Request, call_next):
    s = get_settings()
    open_path = request.url.path == "/health"
    if s.edge_token and not open_path and not is_edge(request) and not is_agent(request):
        return JSONResponse({"detail": "not_found"}, 404)
    return await call_next(request)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "gateway"}


# Before the catch-all proxy.
app.include_router(graphql, prefix="/api/agent/graphql")
app.include_router(router)
