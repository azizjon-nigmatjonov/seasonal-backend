import hashlib
import secrets
from datetime import UTC, datetime, timedelta

import jwt
from pwdlib import PasswordHash
from seasonal_common.settings import get_settings

_hasher = PasswordHash.recommended()  # argon2id
_DUMMY = _hasher.hash("timing-equalizer")

# No 0/O, 1/I/L: people copy the code by hand from a screenshot.
_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password, password_hash)
    except Exception:
        return False


def burn_password_check() -> None:
    """Keep sign-in timing the same when the account doesn't exist."""
    verify_password("not-the-password", _DUMMY)


def new_recovery_code() -> str:
    """20 characters, about 99 bits: strong enough for a plain sha256."""
    raw = "".join(secrets.choice(_ALPHABET) for _ in range(20))
    return "-".join(raw[i : i + 5] for i in range(0, 20, 5))


def hash_recovery_code(code: str) -> str:
    clean = "".join(ch for ch in code.upper() if ch.isalnum())
    return hashlib.sha256(f"recovery:{clean}".encode()).hexdigest()


def same_hash(a: str, b: str) -> bool:
    return secrets.compare_digest(a, b)


def new_link_token() -> tuple[str, str]:
    raw = secrets.token_urlsafe(32)
    return raw, hash_link_token(raw)


def hash_link_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def session_token(user_id: int, session_version: int) -> str:
    s = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "sv": session_version,
        "iat": now,
        "exp": now + timedelta(days=s.session_days),
    }
    return jwt.encode(payload, s.jwt_secret, algorithm="HS256")
