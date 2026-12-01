"""Sends notices to Telegram and takes the owner's Yes or No back.

It asks Telegram for news itself (long polling), so nothing new is open to the
internet. Everything sent is kept as a notice first: a restart loses nothing.
"""

import logging
import re
import threading
from contextlib import contextmanager
from datetime import timedelta

from fastapi import HTTPException
from seasonal_common.caller import Caller
from seasonal_common.db import utcnow
from seasonal_common.settings import get_settings
from seasonal_common.siblings import ServiceDown
from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.orm import Session

from .models import (
    MemberStatus,
    Notice,
    TelegramCode,
    TelegramLink,
    TelegramRequest,
    Trip,
    TripMember,
    database,
)
from .profiles import fetch_profiles, fetch_session
from .telegram_api import Bad, Gone, Refused, Telegram, TelegramError
from .telegram_texts import language, page, when, word, written

log = logging.getLogger("seasonal.telegram")

FRESH = timedelta(hours=24)
# Several changes in a row are told once.
SETTLING = timedelta(seconds=60)
EVERY = 3  # seconds
# yes, no, sure about no, back : trip : person
BUTTON = re.compile(r"([ynNb]):([0-9]{1,15}):([0-9]{1,15})")


def alive(t: Trip) -> bool:
    return not (t.cancelled or t.blocked or t.deleted)


def keyboard(*rows: list[dict | None]) -> dict:
    kept = [[b for b in row if b] for row in rows]
    return {"inline_keyboard": [row for row in kept if row]}


def site(lang: str, path: str, label: str = "open") -> dict | None:
    url = page(lang, path)
    return {"text": word(lang, label), "url": url} if url else None


def yes_no(lang: str, trip_id: int, person_id: int) -> dict:
    key = f"{trip_id}:{person_id}"
    return keyboard(
        [
            {"text": word(lang, "yes"), "callback_data": f"y:{key}"},
            {"text": word(lang, "no"), "callback_data": f"n:{key}"},
        ],
        [site(lang, f"/trips/{trip_id}")],
    )


def are_you_sure(lang: str, trip_id: int, person_id: int) -> dict:
    key = f"{trip_id}:{person_id}"
    return keyboard(
        [
            {"text": word(lang, "sure"), "callback_data": f"N:{key}"},
            {"text": word(lang, "back"), "callback_data": f"b:{key}"},
        ],
        [site(lang, f"/trips/{trip_id}")],
    )


def place(t: Trip, lang: str) -> str:
    return f"{when(t.starts_at, lang)}, {written(t.meeting_point)}"


def asked_text(lang: str, t: Trip, p: TripMember) -> str:
    """No phone and no username: those stay on the site."""
    about = fetch_profiles([p.user_id]).get(p.user_id, {})
    lines = [
        word(lang, "asked", actor=p.username),
        place(t, lang),
        "",
        word(lang, "car", n=p.free_seats) if p.has_car else word(lang, "no_car"),
    ]
    for key in ("ski", "snowboard"):
        if about.get(f"{key}_years") is not None:
            lines.append(word(lang, key, n=about[f"{key}_years"]))
    if p.message:
        lines += ["", written(p.message)]
    return "\n".join(lines)


def concerns(t: Trip, user_id: int) -> bool:
    """A change told a minute later: the trip is still on and they still come."""
    waits = (MemberStatus.asked, MemberStatus.member)
    return alive(t) and any(p.user_id == user_id and p.status in waits for p in t.people)


def outcome_of(t: Trip | None, person_id: int) -> str | None:
    """None: still waits for an answer."""
    if t is None or not alive(t):
        return "was_closed"
    p = next((p for p in t.people if p.user_id == person_id), None)
    if p is None:
        return "was_taken_back"
    if p.status != MemberStatus.asked:
        return "was_accepted" if p.status == MemberStatus.member else "was_declined"
    return "was_closed" if t.starts_at <= utcnow() else None


class Bot:
    def __init__(self, api: Telegram | None = None) -> None:
        self.api = api or Telegram()
        self.name: str | None = None
        self.wake = threading.Event()

    def send(self, chat_id: int, text: str, markup: dict | None = None) -> int:
        params = {"reply_markup": markup} if markup and markup["inline_keyboard"] else {}
        sent = self.api.call(
            "sendMessage",
            chat_id=chat_id,
            text=text,
            parse_mode="HTML",
            link_preview_options={"is_disabled": True},
            **params,
        )
        return sent["message_id"]

    def edit(self, chat_id: int, message_id: int, text: str, markup: dict | None) -> None:
        try:
            self.api.call(
                "editMessageText",
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                parse_mode="HTML",
                reply_markup=markup or {"inline_keyboard": []},
                link_preview_options={"is_disabled": True},
            )
        except (Bad, Gone) as exc:
            log.info("%s", exc)  # deleted by the person, or it already says so

    # --- what people are told ---------------------------------------------------------

    def deliver(self, db: Session) -> None:
        now = utcnow()
        news = and_(
            Notice.kind != "asked",
            Notice.created_at >= TelegramLink.created_at,
            Notice.created_at > now - FRESH,
            or_(Notice.kind != "changed", Notice.created_at < now - SETTLING),
        )
        rows = db.execute(
            select(Notice, TelegramLink)
            .join(TelegramLink, TelegramLink.user_id == Notice.user_id)
            .where(Notice.telegram_at.is_(None), or_(Notice.kind == "asked", news))
            .order_by(Notice.id)
            .limit(20)
        ).all()
        for notice, link in rows:
            try:
                if self._account(db, link) is None:
                    return
                t = notice.trip
                if notice.kind == "asked":
                    self._ask(db, notice, link)
                elif notice.kind != "changed" or concerns(t, notice.user_id):
                    text = word(link.lang, notice.kind, actor=notice.actor)
                    self.send(
                        link.chat_id,
                        f"{text}\n{place(t, link.lang)}",
                        keyboard([site(link.lang, f"/trips/{t.id}") if alive(t) else None]),
                    )
            except Gone:
                self._drop(db, link)
                return
            except Bad as exc:
                log.error("notice %d was not sent: %s", notice.id, exc)
            notice.telegram_at = now
            db.commit()

    def _ask(self, db: Session, notice: Notice, link: TelegramLink) -> None:
        t = notice.trip
        p = next((p for p in t.people if p.username == notice.actor), None)
        if p is None or outcome_of(t, p.user_id):
            return
        if self._request(db, TelegramRequest.person_id == p.user_id, t.id):
            return  # the message with the buttons is already there
        text = asked_text(link.lang, t, p)
        message_id = self.send(link.chat_id, text, yes_no(link.lang, t.id, p.user_id))
        db.add(
            TelegramRequest(
                owner_id=link.user_id,
                chat_id=link.chat_id,
                message_id=message_id,
                trip_id=t.id,
                person_id=p.user_id,
                lang=link.lang,
                text=text,
            )
        )

    @staticmethod
    def _request(db: Session, which, trip_id: int) -> TelegramRequest | None:
        return db.scalar(select(TelegramRequest).where(which, TelegramRequest.trip_id == trip_id))

    def settle(self, db: Session) -> None:
        """Answered here, on the site or not at all any more: the buttons go."""
        for r in db.scalars(select(TelegramRequest)).all():
            t = db.get(Trip, r.trip_id, populate_existing=True)
            if (outcome := outcome_of(t, r.person_id)) is None:
                continue
            link = site(r.lang, f"/trips/{r.trip_id}") if t and alive(t) else None
            text = f"{r.text}\n\n{word(r.lang, outcome)}"
            self.edit(r.chat_id, r.message_id, text, keyboard([link]))
            db.delete(r)
            db.commit()

    def _drop(self, db: Session, link: TelegramLink) -> None:
        from .telegram import forget

        forget(db, link.user_id)
        db.commit()

    # --- what people do -----------------------------------------------------------------

    def handle(self, db: Session, news: dict) -> None:
        if message := news.get("message"):
            if message["chat"]["type"] == "private":
                self._message(db, message)
        elif query := news.get("callback_query"):
            self._button(db, query)
        elif member := news.get("my_chat_member"):
            if member["new_chat_member"]["status"] == "kicked":
                link = self._link(db, member["chat"]["id"])
                if link:
                    self._drop(db, link)

    @staticmethod
    def _link(db: Session, chat_id: int) -> TelegramLink | None:
        return db.scalar(select(TelegramLink).where(TelegramLink.chat_id == chat_id))

    def _message(self, db: Session, message: dict) -> None:
        chat_id = message["chat"]["id"]
        command, _, code = message.get("text", "").strip().partition(" ")
        link = self._link(db, chat_id)
        lang = link.lang if link else language(message.get("from", {}).get("language_code"))
        me = keyboard([site(lang, "/me", "me")])
        if command == "/start" and code:
            try:
                self._connect(db, chat_id, code, lang)
            except ServiceDown:
                self.send(chat_id, word(lang, "again"), me)
        elif command == "/stop":
            if link:
                self._drop(db, link)
            self.send(chat_id, word(lang, "stopped"), me)
        elif link is None:
            self.send(chat_id, word(lang, "start"), me)
        elif account := self._account(db, link):
            self.send(chat_id, word(lang, "linked", actor=account["username"]), me)

    def _connect(self, db: Session, chat_id: int, code: str, lang: str) -> None:
        from .telegram import forget, hashed

        row = db.get(TelegramCode, hashed(code))
        account = fetch_session(row.user_id) if row else None
        if account is None or row.expires_at < utcnow() or row.sv != account["sv"]:
            self.send(chat_id, word(lang, "old"), keyboard([site(lang, "/me", "me")]))
            return
        # A link from somebody else must not quietly take over this chat.
        other = self._link(db, chat_id)
        if other and other.user_id != row.user_id:
            if theirs := self._account(db, other):
                self.send(chat_id, word(lang, "taken", actor=theirs["username"]))
                return
        forget(db, row.user_id)
        db.flush()
        db.add(TelegramLink(user_id=row.user_id, chat_id=chat_id, sv=row.sv, lang=row.lang))
        db.execute(delete(TelegramCode).where(TelegramCode.user_id == row.user_id))
        # People who still wait for an answer are shown here as well.
        db.execute(
            update(Notice)
            .where(Notice.user_id == row.user_id, Notice.kind == "asked")
            .values(telegram_at=None)
        )
        db.commit()
        text = word(row.lang, "linked", actor=account["username"])
        self.send(chat_id, text, keyboard([site(row.lang, "/trips")]))
        self.wake.set()

    def _account(self, db: Session, link: TelegramLink) -> dict | None:
        """None: blocked, or the password changed since. Then the chat is let go."""
        account = fetch_session(link.user_id)
        if account and account["sv"] == link.sv:
            return account
        chat_id, lang = link.chat_id, link.lang
        self._drop(db, link)
        if account:
            me = keyboard([site(lang, "/me", "me")])
            try:
                self.send(chat_id, word(lang, "signed_out"), me)
            except (Bad, Gone) as exc:
                log.info("%s", exc)
        return None

    def _button(self, db: Session, query: dict) -> None:
        chat = query.get("message", {}).get("chat", {})
        sender = query["from"]
        link = self._link(db, chat.get("id", 0)) if chat.get("type") == "private" else None

        def say(key: str, lang: str, alert: bool = False) -> None:
            self.api.call(
                "answerCallbackQuery",
                callback_query_id=query["id"],
                text=word(lang, key),
                show_alert=alert,
            )

        if link is None or sender["id"] != link.chat_id:
            return say("not_linked", language(sender.get("language_code")), alert=True)
        if not (pressed := BUTTON.fullmatch(query.get("data", ""))):
            return say("was_closed", link.lang)
        what, ids = pressed[1], (int(pressed[2]), int(pressed[3]))
        message_id = query["message"]["message_id"]
        if what in ("n", "b"):
            self._buttons(
                link, message_id, (are_you_sure if what == "n" else yes_no)(link.lang, *ids)
            )
            self.api.call("answerCallbackQuery", callback_query_id=query["id"])
            return None
        lang, outcome = link.lang, self._answer(db, link, what == "y", *ids)
        if outcome != "again" and not self._request(
            db, TelegramRequest.message_id == message_id, ids[0]
        ):
            self._buttons(link, message_id, keyboard([site(lang, f"/trips/{ids[0]}")]))
        self.wake.set()
        return say(outcome, lang, alert=not outcome.startswith("was_"))

    def _buttons(self, link: TelegramLink, message_id: int, markup: dict) -> None:
        try:
            self.api.call(
                "editMessageReplyMarkup",
                chat_id=link.chat_id,
                message_id=message_id,
                reply_markup=markup,
            )
        except Bad as exc:
            log.info("%s", exc)

    def _answer(
        self, db: Session, link: TelegramLink, yes: bool, trip_id: int, person_id: int
    ) -> str:
        from . import trips

        user_id = link.user_id
        try:
            account = self._account(db, link)
        except ServiceDown:
            return "again"
        if account is None:
            return "not_linked"
        owner = Caller(user_id=user_id, username=account["username"], role=account["role"])
        try:
            if yes:
                trips.accept(trip_id, person_id, owner, db)
            else:
                # A button can only refuse a request, never remove a member.
                t = trips.load_own(db, trip_id, owner)
                trips.load_person(t, person_id, MemberStatus.asked)
                trips.decline(trip_id, person_id, owner, db)
        except HTTPException as exc:
            db.rollback()
            if exc.detail == "trip_full":
                return "full"
            t = db.get(Trip, trip_id, populate_existing=True)
            mine = t is not None and t.owner_id == user_id
            return (mine and outcome_of(t, person_id)) or "was_closed"
        return "was_accepted" if yes else "was_declined"


bot = Bot()


def _introduce(stop: threading.Event) -> bool:
    while not stop.is_set():
        try:
            bot.name = bot.api.call("getMe")["username"]
            for lang in ("", "uz", "ru", "en"):
                command = {"command": "stop", "description": word(lang or "uz", "stop")}
                bot.api.call("setMyCommands", commands=[command], language_code=lang)
            log.info("the Telegram bot is on")
            return True
        except Bad as exc:
            log.warning("%s", exc)
            return True
        except Refused:
            log.error("Telegram refused TELEGRAM_BOT_TOKEN: notifications stay on the site only")
            return False
        except TelegramError as exc:
            log.warning("%s", exc)
            stop.wait(30)
    return False


def _listen(stop: threading.Event) -> None:
    offset = 0
    while not stop.is_set():
        try:
            updates = bot.api.call(
                "getUpdates",
                offset=offset,
                timeout=25,
                allowed_updates=["message", "callback_query", "my_chat_member"],
            )
        except TelegramError as exc:
            log.warning("%s", exc)
            stop.wait(exc.wait)
            continue
        for news in updates:
            offset = news["update_id"] + 1
            try:
                with database.session() as db:
                    bot.handle(db, news)
            except (TelegramError, ServiceDown) as exc:
                log.warning("%s", exc)
            except Exception:
                log.exception("an update was skipped")


def _speak(stop: threading.Event) -> None:
    while not stop.is_set():
        bot.wake.wait(EVERY)
        bot.wake.clear()
        try:
            with database.session() as db:
                bot.deliver(db)
                bot.settle(db)
        except TelegramError as exc:
            log.warning("%s", exc)
            stop.wait(exc.wait)
        except ServiceDown as exc:
            log.warning("%s", exc)
            stop.wait(30)
        except Exception:
            log.exception("sending failed")
            stop.wait(30)


@contextmanager
def running():
    s = get_settings()
    if s.env == "test" or not s.scheduler_enabled or not s.telegram_bot_token.get_secret_value():
        yield
        return
    stop = threading.Event()

    def start() -> None:
        if _introduce(stop):
            threading.Thread(target=_speak, args=(stop,), daemon=True).start()
            _listen(stop)

    threading.Thread(target=start, daemon=True).start()
    try:
        yield
    finally:
        stop.set()
