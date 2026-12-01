"""Nothing here reaches Telegram: FakeTelegram takes the calls."""

import logging
import re
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from seasonal_common.caller import Caller, internal_headers
from seasonal_common.db import make_engine, utcnow
from seasonal_common.settings import get_settings
from seasonal_common.siblings import ServiceDown
from seasonal_community import profiles, telegram, telegram_bot
from seasonal_community import trips as trip_routes
from seasonal_community.main import app
from seasonal_community.models import (
    Base,
    Notice,
    TelegramCode,
    TelegramLink,
    TelegramRequest,
    Trip,
    TripMember,
    database,
)
from seasonal_community.telegram_api import Bad, Gone, Refused, Telegram, TelegramError
from seasonal_community.telegram_texts import WORDS, when, word
from sqlalchemy import select
from sqlalchemy.pool import StaticPool

OWNER, ANNA, TIMUR = 1, 2, 3
CHAT = {OWNER: 1001, ANNA: 1002, TIMUR: 1003}


def user(uid):
    return Caller(user_id=uid, username=f"rider{uid}").headers()


class FakeTelegram:
    def __init__(self):
        self.calls = []
        self.fail = {}

    def call(self, method, **params):
        if method in self.fail:
            raise self.fail[method]
        self.calls.append((method, params))
        return {"message_id": 500 + len(self.calls)}

    def of(self, method):
        return [p for m, p in self.calls if m == method]

    def sent(self, uid=None):
        return [p for p in self.of("sendMessage") if uid is None or p["chat_id"] == CHAT[uid]]

    def said(self):
        return self.of("answerCallbackQuery")[-1]


class Identity:
    def __init__(self):
        self.sv = {}
        self.blocked = set()
        self.down = False

    def __call__(self, method, url, json=None, timeout=10):
        if self.down:
            raise ServiceDown(url)
        if json is not None:
            return [
                {"id": i, "photo": None, "phone": "+998901112233", "telegram": "secret_tg"}
                | {"ski_years": 4, "snowboard_years": None, "hobbies": ""}
                for i in json["ids"]
            ]
        uid = int(url.split("/")[-2])
        if uid in self.blocked:
            r = httpx.Response(404, request=httpx.Request(method, url))
            raise httpx.HTTPStatusError("gone", request=r.request, response=r)
        return {"username": f"rider{uid}", "role": "user", "sv": self.sv.get(uid, 1)}


@pytest.fixture
def api(monkeypatch):
    fake = FakeTelegram()
    bot = telegram_bot.Bot(fake)
    bot.name = "seasonal_bot"
    monkeypatch.setattr(telegram_bot, "bot", bot)
    monkeypatch.setattr(get_settings(), "app_url", "https://seasonal.test")
    return fake


@pytest.fixture
def identity(monkeypatch):
    fake = Identity()
    monkeypatch.setattr(profiles, "call", fake)
    return fake


@pytest.fixture
def client(api, identity):
    engine = make_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    database.bind(engine)
    for limit in (trip_routes.open_limit, trip_routes.ask_limit, telegram.link_limit):
        limit.reset()
    with TestClient(app) as c:
        c.headers.update(internal_headers())
        yield c


def run(what, *args):
    with database.session() as db:
        getattr(telegram_bot.bot, what)(db, *args)


def rows(model):
    with database.session() as db:
        return db.scalars(select(model)).all()


def message(uid, text, kind="private"):
    sender = {"id": CHAT[uid], "language_code": "en"}
    chat = {"id": CHAT[uid], "type": kind}
    run("handle", {"message": {"chat": chat, "from": sender, "text": text}})


def press(uid, data, message_id=1, chat=None, kind="private"):
    sender = {"id": CHAT[uid], "language_code": "en"}
    where = {"message_id": message_id, "chat": {"id": chat or CHAT[uid], "type": kind}}
    run("handle", {"callback_query": {"id": "q", "from": sender, "data": data, "message": where}})


def code(client, uid, lang="en"):
    r = client.post("/telegram/link", json={"lang": lang}, headers=user(uid))
    assert r.status_code == 200, r.text
    return r.json()["url"].split("start=")[1]


def connect(client, uid, lang="en"):
    message(uid, f"/start {code(client, uid, lang)}")


def open_trip(client, **extra):
    at = (utcnow() + timedelta(hours=30)).isoformat()
    body = {"starts_at": at, "meeting_point": "Chilonzor", "size": 3, "note": ""} | extra
    r = client.post("/trips", json=body, headers=user(OWNER))
    assert r.status_code == 201, r.text
    return r.json()


def ask(client, uid, **extra):
    r = client.post("/trips/1/ask", json=extra, headers=user(uid))
    assert r.status_code == 200, r.text


def answer(client, uid, what="accept"):
    r = client.post(f"/trips/1/people/{uid}/{what}", headers=user(OWNER))
    assert r.status_code == 200, r.text


def member(uid):
    p = next((p for p in rows(TripMember) if p.user_id == uid), None)
    return p.status.value if p else None


def buttons(p):
    return [b["text"] for row in p["reply_markup"]["inline_keyboard"] for b in row]


# --- connecting -----------------------------------------------------------------------------


def test_connecting(client, api):
    assert client.get("/telegram", headers=user(OWNER)).json() == {
        "bot": "seasonal_bot",
        "linked": False,
    }
    link = client.post("/telegram/link", json={"lang": "ru"}, headers=user(OWNER)).json()["url"]
    assert re.fullmatch(r"https://t\.me/seasonal_bot\?start=[\w-]{20,64}", link)
    secret = link.split("=")[1]
    assert secret not in rows(TelegramCode)[0].code_hash  # only its hash is kept
    message(OWNER, f"/start {secret}")
    assert client.get("/telegram", headers=user(OWNER)).json()["linked"]
    assert "rider1" in api.sent(OWNER)[0]["text"] and "Подключено" in api.sent(OWNER)[0]["text"]
    assert not client.get("/telegram", headers=user(ANNA)).json()["linked"]


def test_a_code_works_once_and_for_20_minutes(client, api):
    first, second = code(client, OWNER), code(client, OWNER)  # two open pages
    message(OWNER, f"/start {first}")
    assert len(rows(TelegramLink)) == 1 and not rows(TelegramCode)
    for used in (first, second):
        message(ANNA, f"/start {used}")
    assert [x.chat_id for x in rows(TelegramLink)] == [CHAT[OWNER]]
    late = code(client, ANNA)
    with database.session() as db:
        db.scalar(select(TelegramCode)).expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    message(ANNA, f"/start {late}")
    assert len(rows(TelegramLink)) == 1
    assert "too old" in api.sent(ANNA)[-1]["text"]


def test_guests_cannot_connect(client):
    for r in (
        client.get("/telegram"),
        client.post("/telegram/link", json={}),
        client.delete("/telegram"),
    ):
        assert r.status_code == 401
    r = client.post("/telegram/link", json={}, headers={"x-internal-token": "x"} | user(OWNER))
    assert r.status_code == 401


def test_without_a_bot_there_is_nothing_to_connect(client):
    telegram_bot.bot.name = None
    assert client.get("/telegram", headers=user(OWNER)).json()["bot"] is None
    assert client.post("/telegram/link", json={}, headers=user(OWNER)).status_code == 503


def test_somebody_elses_link_does_not_take_over_a_chat(client, api):
    connect(client, OWNER)
    message(OWNER, f"/start {code(client, ANNA)}")
    assert [x.user_id for x in rows(TelegramLink)] == [OWNER]
    assert "/stop first" in api.sent(OWNER)[-1]["text"]
    message(OWNER, "/stop")
    message(OWNER, f"/start {code(client, ANNA)}")
    assert [x.user_id for x in rows(TelegramLink)] == [ANNA]


def test_a_new_phone_replaces_the_old_one(client):
    connect(client, OWNER)
    message(ANNA, f"/start {code(client, OWNER)}")
    assert [(x.user_id, x.chat_id) for x in rows(TelegramLink)] == [(OWNER, CHAT[ANNA])]


def test_stopping(client, api):
    connect(client, OWNER)
    message(OWNER, "/stop")
    assert not rows(TelegramLink)
    connect(client, OWNER)
    assert client.delete("/telegram", headers=user(OWNER)).status_code == 204
    assert not rows(TelegramLink)
    connect(client, OWNER)
    chat = {"id": CHAT[OWNER], "type": "private"}
    run("handle", {"my_chat_member": {"chat": chat, "new_chat_member": {"status": "kicked"}}})
    assert not rows(TelegramLink)


def test_disconnecting_also_ends_a_code_that_was_not_used(client):
    secret = code(client, OWNER)
    client.delete("/telegram", headers=user(OWNER))
    message(OWNER, f"/start {secret}")
    assert not rows(TelegramLink)


def test_a_new_password_disconnects(client, api, identity):
    old = code(client, ANNA)
    connect(client, OWNER)
    open_trip(client)
    ask(client, TIMUR)
    identity.sv = {OWNER: 2, ANNA: 2}
    run("deliver")
    assert not rows(TelegramLink)
    assert "password changed" in api.sent(OWNER)[-1]["text"]
    assert not any("rider3" in p["text"] for p in api.sent())
    message(ANNA, f"/start {old}")  # got before the password changed
    assert not rows(TelegramLink)


def test_a_blocked_account_is_let_go(client, api, identity):
    connect(client, OWNER)
    open_trip(client)
    ask(client, ANNA)
    identity.blocked.add(OWNER)
    run("deliver")
    assert not rows(TelegramLink) and len(api.sent(OWNER)) == 1
    assert client.post("/telegram/link", json={}, headers=user(OWNER)).status_code == 401


def test_groups_are_not_answered(client, api):
    message(OWNER, f"/start {code(client, OWNER)}", kind="group")
    message(OWNER, "hello", kind="supergroup")
    assert not api.calls and not rows(TelegramLink)


def test_other_messages(client, api):
    message(OWNER, "hello")
    assert "connect" in api.sent(OWNER)[-1]["text"]
    connect(client, OWNER)
    message(OWNER, "hello")
    assert "rider1" in api.sent(OWNER)[-1]["text"]
    run("handle", {"message": {"chat": {"id": 5, "type": "private"}, "photo": []}})
    run("handle", {"edited_message": {}})


def test_identity_is_down_while_connecting(client, api, identity):
    secret = code(client, OWNER)
    identity.down = True
    message(OWNER, f"/start {secret}")
    assert "Try again" in api.sent(OWNER)[-1]["text"] and not rows(TelegramLink)
    identity.down = False
    message(OWNER, f"/start {secret}")
    assert rows(TelegramLink)


# --- telling --------------------------------------------------------------------------------


def test_a_request_comes_with_yes_and_no_and_without_contacts(client, api):
    connect(client, OWNER)
    open_trip(client)
    ask(client, ANNA, has_car=True, free_seats=3, message="Hi <b>there</b> https://evil.com @bad")
    run("deliver")
    run("deliver")
    (_, p) = api.sent(OWNER)
    assert "rider2 asks to join" in p["text"] and "people: 3" in p["text"]
    assert "Skiing, years: 4" in p["text"]
    assert "<code>Hi &lt;b&gt;there&lt;/b&gt; https://evil.com @bad</code>" in p["text"]
    assert "998" not in p["text"] and "secret_tg" not in p["text"]
    assert buttons(p) == ["Yes", "No", "Open on the site"]
    assert p["parse_mode"] == "HTML"
    assert p["reply_markup"]["inline_keyboard"][1][0]["url"] == "https://seasonal.test/en/trips/1"


def test_everybody_is_told_in_their_language(client, api):
    for uid, lang in ((OWNER, "uz"), (ANNA, "ru")):
        connect(client, uid, lang)
    open_trip(client)
    ask(client, ANNA)
    run("deliver")
    assert "qo‘shilmoqchi" in api.sent(OWNER)[-1]["text"]
    answer(client, ANNA)
    run("deliver")
    assert "Вас приняли в группу: rider1" in api.sent(ANNA)[-1]["text"]
    client.post("/trips/1/leave", headers=user(ANNA))
    run("deliver")
    assert "safaringizdan chiqdi" in api.sent(OWNER)[-1]["text"]


def test_only_what_happens_after_connecting_is_told(client, api):
    open_trip(client)
    ask(client, ANNA)
    answer(client, ANNA)
    ask(client, TIMUR)
    connect(client, ANNA)
    connect(client, OWNER)
    run("deliver")
    assert len(api.sent(ANNA)) == 1  # connected, and nothing old
    # but a person who still waits for an answer is shown
    assert "rider3 asks" in api.sent(OWNER)[-1]["text"] and len(api.sent(OWNER)) == 2


def test_the_same_request_is_not_sent_twice(client, api):
    open_trip(client)
    ask(client, ANNA)
    client.post("/notifications/read", headers=user(OWNER))
    client.post("/trips/1/leave", headers=user(ANNA))
    ask(client, ANNA)  # a second notice about the same wish
    connect(client, OWNER)
    run("deliver")
    assert sum("asks to join" in p["text"] for p in api.sent(OWNER)) == 1


def test_a_request_that_was_taken_back_is_not_sent(client, api):
    connect(client, OWNER)
    open_trip(client)
    ask(client, ANNA)
    client.post("/trips/1/leave", headers=user(ANNA))
    run("deliver")
    assert len(api.sent(OWNER)) == 1


def change(client, *places):
    with database.session() as db:
        at = db.get(Trip, 1).starts_at.isoformat()
    for place in places:
        body = {"starts_at": at, "meeting_point": place, "size": 3, "note": ""}
        assert client.put("/trips/1", json=body, headers=user(OWNER)).status_code == 200


def a_minute_later():
    with database.session() as db:
        db.scalar(select(TelegramLink)).created_at -= timedelta(hours=1)
        for n in db.scalars(select(Notice).where(Notice.kind == "changed")):
            n.created_at -= timedelta(seconds=90)
        db.commit()
    run("deliver")
    run("deliver")


def test_changes_in_a_row_are_told_once(client, api):
    connect(client, ANNA)
    open_trip(client)
    ask(client, ANNA)
    answer(client, ANNA)
    run("deliver")
    before = len(api.sent(ANNA))
    change(client, "Yunusobod", "Sergeli")
    run("deliver")
    assert len(api.sent(ANNA)) == before  # not yet: more may come
    a_minute_later()
    assert len(api.sent(ANNA)) == before + 1 and "Sergeli" in api.sent(ANNA)[-1]["text"]


@pytest.mark.parametrize("then", ["cancelled", "left"])
def test_a_change_is_not_told_after_the_end(client, api, then):
    connect(client, ANNA)
    open_trip(client)
    ask(client, ANNA)
    answer(client, ANNA)
    change(client, "Sergeli")
    if then == "cancelled":
        client.delete("/trips/1", headers=user(OWNER))
    else:
        client.post("/trips/1/leave", headers=user(ANNA))
    a_minute_later()
    texts = [p["text"] for p in api.sent(ANNA)]
    assert not any("changed the time" in x for x in texts)
    assert any("cancelled" in x for x in texts) == (then == "cancelled")


def test_a_cancelled_trip_has_no_button_to_it(client, api):
    connect(client, ANNA)
    open_trip(client)
    ask(client, ANNA)
    answer(client, ANNA)
    client.delete("/trips/1", headers=user(OWNER))
    run("deliver")
    assert "cancelled the trip" in api.sent(ANNA)[-1]["text"]
    assert "reply_markup" not in api.sent(ANNA)[-1]


def test_people_who_did_not_connect_get_nothing(client, api):
    open_trip(client)
    ask(client, ANNA)
    answer(client, ANNA)
    run("deliver")
    assert not api.calls


def test_telegram_is_down_and_nothing_is_lost(client, api):
    connect(client, OWNER)
    open_trip(client)
    ask(client, ANNA)
    api.fail["sendMessage"] = TelegramError("sendMessage: ConnectError")
    with pytest.raises(TelegramError):
        run("deliver")
    del api.fail["sendMessage"]
    run("deliver")
    assert "asks to join" in api.sent(OWNER)[-1]["text"]


def test_a_person_who_blocked_the_bot_is_let_go(client, api):
    connect(client, OWNER)
    open_trip(client)
    ask(client, ANNA)
    api.fail["sendMessage"] = Gone("sendMessage: blocked")
    run("deliver")
    assert not rows(TelegramLink)


def test_one_bad_message_does_not_stop_the_others(client, api):
    connect(client, OWNER)
    open_trip(client)
    ask(client, ANNA)
    api.fail["sendMessage"] = Bad("sendMessage: can't parse")
    run("deliver")
    del api.fail["sendMessage"]
    ask(client, TIMUR)
    run("deliver")
    assert [("rider3" in p["text"]) for p in api.sent(OWNER)] == [False, True]


# --- answering ------------------------------------------------------------------------------


def asked(client, *people):
    connect(client, OWNER)
    open_trip(client)
    for uid in people or (ANNA,):
        ask(client, uid)
    run("deliver")
    return rows(TelegramRequest)[0].message_id


def test_yes(client, api):
    connect(client, ANNA)
    message_id = asked(client)
    press(OWNER, "y:1:2", message_id)
    assert member(ANNA) == "member"
    assert api.said()["text"] == "You accepted." and not api.said()["show_alert"]
    run("settle")
    (done,) = api.of("editMessageText")
    assert done["message_id"] == message_id and done["text"].endswith("You accepted.")
    assert buttons(done) == ["Open on the site"]
    assert not rows(TelegramRequest)
    run("deliver")
    assert "accepted you" in api.sent(ANNA)[-1]["text"]
    left = client.get("/notifications", headers=user(OWNER)).json()
    assert left["requests"] == []


def test_no_asks_once_more(client, api):
    message_id = asked(client)
    press(OWNER, "n:1:2", message_id)
    assert member(ANNA) == "asked"
    assert buttons(api.of("editMessageReplyMarkup")[-1])[:2] == ["Yes, decline", "Back"]
    press(OWNER, "b:1:2", message_id)
    assert buttons(api.of("editMessageReplyMarkup")[-1])[:2] == ["Yes", "No"]
    press(OWNER, "N:1:2", message_id)
    assert member(ANNA) == "declined"
    run("settle")
    assert api.of("editMessageText")[-1]["text"].endswith("You declined.")


def test_answered_on_the_site(client, api):
    asked(client)
    run("settle")
    assert not api.of("editMessageText") and len(rows(TelegramRequest)) == 1
    answer(client, ANNA)
    run("settle")
    run("settle")
    assert [p["text"].split("\n")[-1] for p in api.of("editMessageText")] == ["You accepted."]


@pytest.mark.parametrize(
    ("what", "end"),
    [("leave", "taken back."), ("cancel", "no longer open."), ("late", "no longer open.")],
)
def test_a_request_that_ended(client, api, what, end):
    asked(client)
    if what == "leave":
        client.post("/trips/1/leave", headers=user(ANNA))
    elif what == "cancel":
        client.delete("/trips/1", headers=user(OWNER))
    else:
        with database.session() as db:
            db.get(Trip, 1).starts_at = utcnow() - timedelta(minutes=1)
            db.commit()
    run("settle")
    assert api.of("editMessageText")[-1]["text"].endswith(end)


def test_a_full_group(client, api):
    connect(client, OWNER)
    open_trip(client, size=2)
    ask(client, ANNA)
    ask(client, TIMUR)
    run("deliver")
    press(OWNER, "y:1:2")
    press(OWNER, "y:1:3")
    assert "full" in api.said()["text"] and api.said()["show_alert"]
    assert member(TIMUR) == "asked"
    run("settle")
    assert len(rows(TelegramRequest)) == 1  # the owner can still make it bigger or say No


def test_only_the_owner_can_answer(client, api):
    message_id = asked(client)
    connect(client, TIMUR)
    for data in ("y:1:2", "N:1:2", "n:1:2"):
        press(TIMUR, data, message_id)
    press(ANNA, "y:1:2", message_id)  # not connected
    assert api.said()["text"] == "This chat is not connected."
    press(TIMUR, "y:1:2", message_id, chat=CHAT[OWNER])  # a forwarded message
    press(OWNER, "y:1:2", message_id, kind="group")
    assert member(ANNA) == "asked"


def test_odd_buttons(client, api):
    asked(client)
    for data in ("", "y", "y:1", "y:a:b", "x:1:2", "y:99:2", "y:1:99", "N:1:1", "y:1:1", "y:²:2"):
        press(OWNER, data)
    run("handle", {"callback_query": {"id": "q", "from": {"id": 1}, "data": "y:1:2"}})
    assert member(ANNA) == "asked" and member(OWNER) == "member"


def test_an_old_no_button_does_not_remove_a_member(client, api):
    message_id = asked(client)
    answer(client, ANNA)
    press(OWNER, "N:1:2", message_id)
    assert member(ANNA) == "member"
    assert api.said()["text"] == "You accepted."


def test_after_a_new_password_the_buttons_do_nothing(client, api, identity):
    message_id = asked(client)
    identity.sv = {OWNER: 2}
    press(OWNER, "y:1:2", message_id)
    assert member(ANNA) == "asked" and not rows(TelegramLink)


def test_identity_is_down_while_answering(client, api, identity):
    message_id = asked(client)
    identity.down = True
    press(OWNER, "y:1:2", message_id)
    assert "Try again" in api.said()["text"] and member(ANNA) == "asked"
    identity.down = False
    press(OWNER, "y:1:2", message_id)
    assert member(ANNA) == "member"


def test_a_message_from_before_reconnecting_still_works(client, api):
    message_id = asked(client)
    message(OWNER, "/stop")
    connect(client, OWNER)
    run("deliver")
    assert rows(TelegramRequest)[0].message_id != message_id
    press(OWNER, "y:1:2", message_id)
    assert member(ANNA) == "member"
    assert buttons(api.of("editMessageReplyMarkup")[-1]) == ["Open on the site"]


def test_a_deleted_message_does_not_stop_the_rest(client, api):
    asked(client, ANNA, TIMUR)
    answer(client, ANNA)
    answer(client, TIMUR, "decline")
    api.fail["editMessageText"] = Bad("editMessageText: message to edit not found")
    run("settle")
    assert not rows(TelegramRequest)


# --- the API and the words ------------------------------------------------------------------


TOKEN = "123456:do-not-print-me"


@pytest.mark.parametrize(
    ("code", "body", "kind"),
    [
        (401, {"description": "Unauthorized"}, Refused),
        (403, {"description": "Forbidden: bot was blocked by the user"}, Gone),
        (400, {"description": "Bad Request: chat not found"}, Gone),
        (400, {"description": "Bad Request: can't parse"}, Bad),
        (429, {"description": "Too Many", "parameters": {"retry_after": 7}}, TelegramError),
        (502, None, TelegramError),
    ],
)
def test_the_token_is_never_in_an_error_or_a_log(monkeypatch, caplog, code, body, kind):
    monkeypatch.setattr(get_settings(), "telegram_bot_token", SecretStr(TOKEN))

    def reply(request):
        assert TOKEN in str(request.url)
        return httpx.Response(code, json=body) if body else httpx.Response(code, text="<html>")

    caplog.set_level(logging.INFO)
    telegram_api = Telegram(httpx.Client(transport=httpx.MockTransport(reply)))
    with pytest.raises(kind) as e:
        telegram_api.call("sendMessage", chat_id=1)
    assert e.value.wait == (7 if code == 429 else 600 if code == 401 else 5)
    assert "do-not-print-me" not in str(e.value) + caplog.text + repr(get_settings())


def test_no_network(monkeypatch, caplog):
    monkeypatch.setattr(get_settings(), "telegram_bot_token", SecretStr(TOKEN))

    def broken(request):
        raise httpx.ConnectError(f"cannot reach {request.url}", request=request)

    telegram_api = Telegram(httpx.Client(transport=httpx.MockTransport(broken)))
    try:
        telegram_api.call("getUpdates")
    except TelegramError:
        logging.getLogger("x").exception("failed")
    assert "ConnectError" in caplog.text and "do-not-print-me" not in caplog.text


def test_every_language_has_every_word():
    keys = set(WORDS["uz"])
    assert all(set(w) == keys for w in WORDS.values())
    names = {k: set(re.findall(r"{(\w+)}", v)) for k, v in WORDS["uz"].items()}
    for lang in WORDS.values():
        assert {k: set(re.findall(r"{(\w+)}", v)) for k, v in lang.items()} == names
        assert not any(c in v for v in lang.values() for c in "<>&—")


def test_dates_and_names():
    at = utcnow().replace(2027, 1, 3, 4, 30)  # Sunday, 09:30 in Tashkent
    assert when(at, "uz") == "yak, 3-yan 09:30"
    assert when(at, "ru") == "вс, 3 янв 09:30"
    assert when(at, "en") == "Sun, 3 Jan 09:30"
    assert word("en", "left", actor="evil.com") == "<code>evil.com</code> left your trip"
