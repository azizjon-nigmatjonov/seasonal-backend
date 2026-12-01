"""How to reach a person, as they type it: checked and written in one way."""

import re


def uz_phone(v: str) -> str:
    digits = re.sub(r"\D", "", v)
    if len(digits) == 9:
        digits = "998" + digits
    if not re.fullmatch(r"998\d{9}", digits):
        raise ValueError("an Uzbek phone number, like +998 90 123 45 67")
    return "+" + digits


def optional_uz_phone(v: str | None) -> str | None:
    return uz_phone(v) if v else None


def telegram_name(v: str | None) -> str | None:
    if not v:
        return None
    v = v.strip().removeprefix("https://t.me/").lstrip("@")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", v):
        raise ValueError("a Telegram username")
    return v
