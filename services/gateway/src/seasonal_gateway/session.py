"""Turn a request's cookie (or the agent's bearer token) into a Caller."""

import secrets
import time
from ipaddress import ip_address, ip_network

import httpx
import jwt
from fastapi import Request
from seasonal_common.caller import Caller, internal_headers
from seasonal_common.settings import get_settings

DEVICE_COOKIE = "seasonal_device"
_CACHE_SECONDS = 60
# user id -> (checked at, {"username", "role", "sv"} or None)
_sessions: dict[int, tuple[float, dict | None]] = {}


def forget(user_id: int | None = None) -> None:
    if user_id is None:
        _sessions.clear()
    else:
        _sessions.pop(user_id, None)


def is_agent(request: Request) -> bool:
    given = request.headers.get("x-agent-token", "")
    return bool(given) and secrets.compare_digest(
        given.encode(), get_settings().agent_token.encode()
    )


def is_edge(request: Request) -> bool:
    """The website's server, which knows EDGE_TOKEN."""
    token = get_settings().edge_token
    given = request.headers.get("x-edge-token", "")
    return bool(token) and secrets.compare_digest(given.encode(), token.encode())


def client_ip(request: Request) -> str:
    """The nearest address that is not one of our proxies; never what a client claims."""
    peer = request.client.host if request.client else "unknown"
    if is_agent(request):
        return _valid(request.headers.get("x-client-ip")) or peer
    if is_edge(request) and (seen := _valid(request.headers.get("x-edge-client-ip"))):
        return seen
    if not _trusted(peer):
        return peer
    chain = [_valid(x.strip()) for x in request.headers.get("x-forwarded-for", "").split(",")]
    for hop in reversed(chain):
        if hop is None:
            break
        if not _trusted(hop):
            return hop
    return peer


def _trusted(value: str) -> bool:
    if not _valid(value):
        return False
    nets = (n.strip() for n in get_settings().trusted_proxies.split(","))
    return any(ip_address(value) in ip_network(n) for n in nets if n)


def _valid(value: str | None) -> str | None:
    try:
        return str(ip_address(value or ""))
    except ValueError:
        return None


def sign_device(raw: str) -> str:
    return jwt.encode({"d": raw}, get_settings().jwt_secret, algorithm="HS256")


def device_id(request: Request) -> str | None:
    if is_agent(request) and request.headers.get("x-device-id"):
        return request.headers["x-device-id"][:64]
    try:
        token = request.cookies.get(DEVICE_COOKIE, "")
        return jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])["d"]
    except (jwt.PyJWTError, KeyError):
        return None


def session_jwt(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    # Browsers use the cookie. Only the agent may carry a user's token.
    if is_agent(request) and header.startswith("Bearer "):
        return header.removeprefix("Bearer ")
    return request.cookies.get(get_settings().cookie_name)


async def _session_of(http: httpx.AsyncClient, user_id: int) -> dict | None:
    cached = _sessions.get(user_id)
    if cached and time.monotonic() - cached[0] < _CACHE_SECONDS:
        return cached[1]
    url = f"{get_settings().identity_url}/internal/users/{user_id}/session"
    r = await http.get(url, headers=internal_headers())
    if r.status_code == 404:
        data = None
    else:
        r.raise_for_status()
        data = r.json()
    if len(_sessions) > 10_000:
        _sessions.clear()
    _sessions[user_id] = (time.monotonic(), data)
    return data


async def caller_of(request: Request, http: httpx.AsyncClient) -> Caller:
    guest = Caller(device_id=device_id(request), ip=client_ip(request))
    token = session_jwt(request)
    if not token:
        return guest
    try:
        claims = jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])
        user_id, version = int(claims["sub"]), claims["sv"]
    except (jwt.PyJWTError, KeyError, ValueError):
        return guest
    try:
        data = await _session_of(http, user_id)
    except httpx.HTTPError:
        return guest  # identity is down: people can still read
    if data is None or data["sv"] != version:
        return guest
    return Caller(user_id, data["username"], data["role"], guest.device_id, guest.ip)
