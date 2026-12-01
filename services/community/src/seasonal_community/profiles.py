"""Photos, experience and contacts are kept by the identity service."""

import logging
from collections.abc import Iterable

import httpx
from seasonal_common.settings import get_settings
from seasonal_common.siblings import ServiceDown, call

log = logging.getLogger("seasonal.profiles")


def fetch_session(user_id: int) -> dict | None:
    """username, role and sv; None for a blocked account. Raises ServiceDown."""
    try:
        return call("GET", f"{get_settings().identity_url}/internal/users/{user_id}/session")
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return None
        raise ServiceDown("session") from exc


def fetch_profiles(ids: Iterable[int]) -> dict[int, dict]:
    url = f"{get_settings().identity_url}/internal/profiles"
    try:
        rows = call("POST", url, json={"ids": sorted(set(ids))}, timeout=3)
    except ServiceDown as exc:
        log.warning("profiles: %s", exc)
        return {}  # names and cars are still worth showing
    return {p.pop("id"): p for p in rows}
