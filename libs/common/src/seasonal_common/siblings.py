"""Call another service with the internal token."""

import logging
from typing import Any

import httpx

from .caller import Caller, internal_headers

log = logging.getLogger("seasonal.siblings")


class ServiceDown(RuntimeError):
    pass


def call(
    method: str, url: str, *, caller: Caller | None = None, timeout: float = 10, **kwargs: Any
) -> Any:
    try:
        r = httpx.request(method, url, headers=internal_headers(caller), timeout=timeout, **kwargs)
    except httpx.RequestError as exc:
        raise ServiceDown(f"{url}: {exc}") from exc
    if r.status_code >= 500:
        raise ServiceDown(f"{url}: {r.status_code}")
    r.raise_for_status()
    return r.json() if r.content else None
