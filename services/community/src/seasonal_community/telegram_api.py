"""The few Bot API calls we need. The token is part of every address, so no
address and no httpx error may reach a log or leave this file."""

import logging
from typing import Any

import httpx
from seasonal_common.settings import get_settings

logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs addresses at INFO


class TelegramError(RuntimeError):
    """Try again later."""

    def __init__(self, message: str, wait: float = 5) -> None:
        super().__init__(message)
        self.wait = wait


class Gone(TelegramError):
    """The person blocked the bot or deleted the chat."""


class Bad(TelegramError):
    """This will not work later either, for example a message that was deleted."""


class Refused(TelegramError):
    """The token is wrong."""


class Telegram:
    def __init__(self, http: httpx.Client | None = None) -> None:
        self._http = http or httpx.Client(timeout=httpx.Timeout(10, read=40))

    def call(self, method: str, **params: Any) -> Any:
        s = get_settings()
        url = f"{s.telegram_api}/bot{s.telegram_bot_token.get_secret_value()}/{method}"
        try:
            r = self._http.post(url, json=params)
            data = r.json()
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
            raise TelegramError(f"{method}: {type(exc).__name__}") from None
        if data.get("ok"):
            return data["result"]
        code, why = r.status_code, str(data.get("description", ""))
        if code in (401, 404):
            raise Refused(f"{method}: {code}", wait=600)
        if code == 403 or "chat not found" in why:
            raise Gone(f"{method}: {why}")
        if code == 400:
            raise Bad(f"{method}: {why}")
        wait = data.get("parameters", {}).get("retry_after", 30 if code == 409 else 5)
        raise TelegramError(f"{method}: {code} {why}", wait=wait)
