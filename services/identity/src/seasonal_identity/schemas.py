import re
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, EmailStr, Field
from seasonal_common.contacts import optional_uz_phone, telegram_name

_USERNAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9_.]{1,22}[A-Za-z0-9])$")
_RESERVED = {
    "admin",
    "administrator",
    "seasonal",
    "moderator",
    "support",
    "agent",
    "system",
    "root",
}


def _username(value: str) -> str:
    value = value.strip()
    if not _USERNAME.match(value):
        raise ValueError("3 to 24 letters, digits, dot or underscore")
    if value.lower() in _RESERVED:
        raise ValueError("this username is reserved")
    return value


Username = Annotated[str, AfterValidator(_username)]
Password = Annotated[str, Field(min_length=8, max_length=128)]
Locale = Literal["uz", "ru", "en"]


class RegisterIn(BaseModel):
    username: Username
    password: Password
    locale: Locale = "uz"


class LoginIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=128)


class RecoverIn(BaseModel):
    username: str = Field(max_length=64)
    recovery_code: str = Field(max_length=64)
    new_password: Password


class EmailIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)


class ForgotIn(BaseModel):
    identifier: str = Field(max_length=254, description="username or email")


class TokenIn(BaseModel):
    token: str = Field(max_length=128)


class ResetIn(TokenIn):
    new_password: Password


class PasswordIn(BaseModel):
    password: str = Field(max_length=128)


Years = Annotated[int | None, Field(ge=0, le=80)]


class Shown(BaseModel):
    """What people with an account see next to the name."""

    ski_years: Years = None
    snowboard_years: Years = None
    hobbies: Annotated[str | None, Field(max_length=200)] = None


class ProfileIn(Shown):
    phone: Annotated[str | None, AfterValidator(optional_uz_phone)] = None
    telegram: Annotated[str | None, AfterValidator(telegram_name)] = None


class UserOut(Shown):
    """The user's own account: never an answer about somebody else."""

    id: int
    username: str
    role: str
    locale: str
    has_email: bool
    email_verified: bool
    phone: str | None
    telegram: str | None
    photo: str | None


class IdsIn(BaseModel):
    ids: Annotated[list[int], Field(max_length=2000)]


class ProfileOut(Shown):
    """For the community service, which decides who sees what."""

    id: int
    photo: str | None
    phone: str | None
    telegram: str | None


class RegisteredOut(BaseModel):
    user: UserOut
    # Shown once. Only its hash is stored.
    recovery_code: str


class OkOut(BaseModel):
    ok: bool = True
