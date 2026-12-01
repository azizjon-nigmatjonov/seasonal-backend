"""Public REST API: check who is calling, then pass the request on."""

import secrets
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request, Response, status
from seasonal_common.caller import internal_headers
from seasonal_common.limits import RateLimiter
from seasonal_common.settings import get_settings

from .session import DEVICE_COOKIE, caller_of, device_id, forget, is_agent, session_jwt, sign_device

router = APIRouter(prefix="/api")

MAX_BODY = 12 * 1024 * 1024
# First path part -> the service behind it. Anything else is not public.
ROUTES = {
    "auth": "identity",
    "submissions": "content",
    "articles": "content",
    "debates": "content",
    "alerts": "content",
    "news": "content",
    "complaints": "content",
    "guide": "content",
    "admin": "content",
    "listings": "market",
    "instructors": "community",
    "trips": "community",
    "notifications": "community",
    "telegram": "community",
    "agent": "agent",
}
AGENT_PATHS = {"agent/chat", "agent/listing-draft", "agent/health"}
_KEEP_REQUEST = ("content-type", "accept", "accept-language")
_KEEP_RESPONSE = ("content-type", "cache-control", "etag", "last-modified", "retry-after")

everyone = RateLimiter(300, 60)
writes = RateLimiter(60, 60)
chat_day = RateLimiter(10_000, 86400)


def check_origin(request: Request) -> None:
    """A cookie session may only be used by our own pages."""
    origin = request.headers.get("origin")
    if origin is None or is_agent(request):
        return
    if urlsplit(origin).netloc != urlsplit(get_settings().app_url).netloc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="wrong_origin")


async def read_body(request: Request) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, detail="too_large")
    return bytes(body)


@router.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def forward(path: str, request: Request) -> Response:
    s = get_settings()
    http: httpx.AsyncClient = request.app.state.http
    parts = path.split("/")
    service = ROUTES.get(parts[0])
    if service is None or ".." in parts or "" in parts:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    if service == "agent" and path not in AGENT_PATHS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")

    caller = await caller_of(request, http)
    everyone.check(f"ip:{caller.ip}")
    write = request.method != "GET"
    if write:
        check_origin(request)
        writes.check(f"ip:{caller.ip}")
    if service == "agent" and write:
        if caller.user_id:
            chat_day.check(f"user:{caller.user_id}", max_hits=s.chat_per_day_user)
        else:
            # Cookies can be cleared, so guests are counted by address too.
            chat_day.check(f"ip:{caller.ip}", max_hits=s.chat_per_day_guest * 5)
            chat_day.check(f"device:{caller.device_id or caller.ip}", max_hits=s.chat_per_day_guest)

    headers = internal_headers(caller)
    headers |= {k: v for k in _KEEP_REQUEST if (v := request.headers.get(k))}
    if service == "agent" and (token := session_jwt(request)) and caller.user_id:
        headers["X-User-Token"] = token
    url = f"{getattr(s, f'{service}_url')}/{path}"
    try:
        r = await http.request(
            request.method,
            url,
            params=request.query_params.multi_items(),
            content=await read_body(request) if write else None,
            headers=headers,
            timeout=120 if service == "agent" else 20,
        )
    except httpx.RequestError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail="service_unavailable"
        ) from exc

    out = Response(
        r.content,
        r.status_code,
        # Answers differ per person: a cache on the way may keep only what says so.
        headers={"cache-control": "private, no-store"}
        | {k: v for k in _KEEP_RESPONSE if (v := r.headers.get(k))},
    )
    cookie = {"httponly": True, "samesite": "lax", "secure": s.cookie_secure, "path": "/"}
    if token := r.headers.get("x-session-token"):
        out.set_cookie(s.cookie_name, token, max_age=s.session_days * 86400, **cookie)
        forget(caller.user_id)
    elif r.headers.get("x-session-clear"):
        out.delete_cookie(s.cookie_name, **cookie)
        forget(caller.user_id)
    if parts[-1] == "block":
        forget()
    # Photos are kept by shared caches, which must not hold somebody's cookie.
    photo = parts[1:2] == ["photos"]
    if device_id(request) is None and not photo and not is_agent(request):
        raw = secrets.token_urlsafe(16)
        out.set_cookie(DEVICE_COOKIE, sign_device(raw), max_age=365 * 86400, **cookie)
    return out
