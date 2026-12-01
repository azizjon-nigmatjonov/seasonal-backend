"""Reset and verify links, in the user's language."""

import html
import logging
import smtplib
from email.message import EmailMessage

import httpx
from seasonal_common.settings import get_settings

log = logging.getLogger("seasonal.email")
OUTBOX: list[dict] = []  # tests read this with the console backend

_TEXT = {
    "reset": {
        "uz": (
            "Parolni tiklash",
            "{name}, yangi parol o‘rnatish uchun havola (1 soat amal qiladi):",
        ),
        "ru": ("Сброс пароля", "{name}, ссылка для нового пароля (действует 1 час):"),
        "en": (
            "Reset your password",
            "{name}, use this link to set a new password (valid 1 hour):",
        ),
    },
    "verify": {
        "uz": ("Emailni tasdiqlang", "{name}, emailingizni tasdiqlash havolasi:"),
        "ru": ("Подтвердите email", "{name}, ссылка для подтверждения email:"),
        "en": ("Confirm your email", "{name}, use this link to confirm your email:"),
    },
}


def send_link(kind: str, to: str, locale: str, name: str, path: str) -> None:
    s = get_settings()
    subject, line = _TEXT[kind].get(locale) or _TEXT[kind]["en"]
    prefix = "" if locale == "uz" else f"/{locale}"
    link = f"{s.app_url.rstrip('/')}{prefix}{path}"
    body = f"{line.format(name=name)}\n\n{link}\n\nSeasonal"
    try:
        _send(to, f"{subject} · Seasonal", body)
    except Exception:  # an email failure must not break the request
        log.exception("email to a user failed")


def _send(to: str, subject: str, body: str) -> None:
    s = get_settings()
    if s.email_backend == "console":
        OUTBOX.append({"to": to, "subject": subject, "text": body})
        del OUTBOX[:-50]
        log.warning("\nEmail to %s\nSubject: %s\n\n%s\n", to, subject, body)
        return
    if s.email_backend == "resend":
        httpx.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {s.resend_api_key}"},
            json={
                "from": s.email_from,
                "to": [to],
                "subject": subject,
                "text": body,
                "html": f"<pre style='font:16px/1.5 sans-serif'>{html.escape(body)}</pre>",
            },
            timeout=15,
        ).raise_for_status()
        return
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = s.email_from, to, subject
    msg.set_content(body)
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as smtp:
        smtp.starttls()
        if s.smtp_username:
            smtp.login(s.smtp_username, s.smtp_password)
        smtp.send_message(msg)
