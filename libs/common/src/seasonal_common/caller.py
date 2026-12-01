"""Who is calling a service.

Only the gateway (and sibling services) know ``INTERNAL_TOKEN``, so a service
believes the ``X-User-*`` headers next to it. The gateway strips any such
headers a client sends.
"""

import secrets
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from .settings import get_settings


@dataclass(frozen=True, slots=True)
class Caller:
    user_id: int | None = None
    username: str | None = None
    role: str = "guest"
    device_id: str | None = None
    ip: str = "unknown"

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    def headers(self) -> dict[str, str]:
        out = {"X-User-Role": self.role, "X-Client-IP": self.ip}
        if self.user_id is not None:
            out["X-User-Id"] = str(self.user_id)
            out["X-User-Name"] = self.username or ""
        if self.device_id:
            out["X-Device-Id"] = self.device_id
        return out


def internal_headers(caller: Caller | None = None) -> dict[str, str]:
    base = {"X-Internal-Token": get_settings().internal_token}
    return {**base, **(caller.headers() if caller else {})}


def require_internal(request: Request) -> None:
    given = request.headers.get("x-internal-token", "")
    if not secrets.compare_digest(given.encode(), get_settings().internal_token.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="internal_only")


def get_caller(request: Request, _: Annotated[None, Depends(require_internal)]) -> Caller:
    h = request.headers
    uid = h.get("x-user-id")
    return Caller(
        user_id=int(uid) if uid and uid.isdigit() else None,
        username=h.get("x-user-name") or None,
        role=h.get("x-user-role", "guest"),
        device_id=h.get("x-device-id"),
        ip=h.get("x-client-ip", "unknown"),
    )


def get_user(caller: Annotated[Caller, Depends(get_caller)]) -> Caller:
    if caller.user_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="not_authenticated")
    return caller


def get_admin(caller: Annotated[Caller, Depends(get_user)]) -> Caller:
    if not caller.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="admin_only")
    return caller


AnyCaller = Annotated[Caller, Depends(get_caller)]
UserCaller = Annotated[Caller, Depends(get_user)]
AdminCaller = Annotated[Caller, Depends(get_admin)]
InternalOnly = Depends(require_internal)
