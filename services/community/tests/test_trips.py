from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from seasonal_common.caller import Caller, internal_headers
from seasonal_common.db import make_engine, utcnow
from seasonal_common.siblings import ServiceDown
from seasonal_community import profiles
from seasonal_community import trips as module
from seasonal_community.main import app
from seasonal_community.models import Base, Trip, database
from sqlalchemy.pool import StaticPool

GUEST = Caller(ip="2.2.2.2").headers()
OWNER, ANNA, TIMUR, ZARA = 1, 2, 3, 4


def user(uid):
    return Caller(user_id=uid, username=f"rider{uid}").headers()


def stored(ids):
    """What identity answers."""
    return {
        i: {
            "photo": f"/api/auth/photos/{i}.webp",
            "phone": f"+99890000000{i}",
            "telegram": f"rider_{i}",
            "ski_years": i,
            "snowboard_years": None,
            "hobbies": "chess",
        }
        for i in ids
    }


def identity(method, url, json, timeout):
    return [{"id": i} | p for i, p in stored(json["ids"]).items()]


@pytest.fixture
def client(monkeypatch):
    engine = make_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    database.bind(engine)
    module.open_limit.reset()
    module.ask_limit.reset()
    monkeypatch.setattr(profiles, "call", identity)
    with TestClient(app) as c:
        c.headers.update(internal_headers())
        yield c


def at(hours):
    return (utcnow() + timedelta(hours=hours)).isoformat()


def body(**extra):
    return {"starts_at": at(30), "meeting_point": "Chilonzor", "size": 3, "note": ""} | extra


def open_trip(client, **extra):
    return client.post("/trips", json=body(**extra), headers=user(OWNER))


def ask(client, uid, **extra):
    return client.post("/trips/1/ask", json=extra, headers=user(uid))


def answer(client, uid, what="accept", by=OWNER):
    return client.post(f"/trips/1/people/{uid}/{what}", headers=user(by))


def see(client, uid=None):
    return client.get("/trips/1", headers=user(uid) if uid else GUEST).json()


def told(client, uid):
    r = client.get("/notifications", headers=user(uid)).json()
    return r["unread"], [(n["kind"], n["actor"]) for n in r["items"]]


def waiting(client, uid=OWNER):
    r = client.get("/notifications", headers=user(uid)).json()
    assert r["unread"] >= len(r["requests"])
    return [(x["trip_id"], x["user_id"]) for x in r["requests"]]


def test_the_owner_is_the_first_member(client):
    t = open_trip(client, has_car=True, free_seats=2).json()
    assert (t["people"], t["cars"], t["free_seats"], t["my_status"]) == (1, 1, 2, "owner")
    assert client.post("/trips", json=body(), headers=GUEST).status_code == 401


def test_joining_needs_the_owners_answer(client):
    open_trip(client)
    t = ask(client, ANNA, message="Hi!").json()
    assert (t["my_status"], t["people"]) == ("asked", 1)
    assert told(client, OWNER) == (1, []) and waiting(client) == [(1, ANNA)]
    seen = see(client, OWNER)
    assert seen["requests_count"] == 1 and seen["requests"][0]["message"] == "Hi!"
    assert answer(client, ANNA).json()["people"] == 2
    assert see(client, ANNA)["my_status"] == "member"
    assert told(client, OWNER) == (0, [("asked", "rider2")])  # answered: history
    assert told(client, ANNA) == (1, [("accepted", "rider1")])


def test_who_sees_what(client):
    open_trip(client)
    ask(client, ANNA, message="secret")
    ask(client, TIMUR)
    answer(client, TIMUR)
    guest = see(client)
    assert (guest["people"], guest["members"], guest["owner"]) == (2, [], None)
    # an account: names, photo, experience, hobbies; no contacts and no requests
    zara = see(client, ZARA)
    assert [m["username"] for m in zara["members"]] == ["rider1", "rider3"]
    assert zara["members"][0]["photo"] and zara["members"][0]["hobbies"] == "chess"
    assert all(m["phone"] is m["telegram"] is None for m in zara["members"])
    assert (zara["requests"], zara["requests_count"]) == ([], 0)
    # asked, not accepted: the same
    anna = see(client, ANNA)
    assert all(m["phone"] is None for m in anna["members"])
    # in the group: contacts of the group, not of those who asked
    timur = see(client, TIMUR)
    assert all(m["phone"] and m["telegram"] for m in timur["members"])
    assert timur["requests"] == []
    # the owner also sees who asks
    owner = see(client, OWNER)
    assert owner["requests"][0]["telegram"] == "rider_2"
    # the list never has contacts of others
    for uid in (ANNA, TIMUR, OWNER):
        for m in client.get("/trips", headers=user(uid)).json()[0]["members"]:
            assert m["phone"] is None or m["me"]


def test_contacts_disappear_after_the_trip(client):
    open_trip(client)
    ask(client, ANNA)
    answer(client, ANNA)
    with database.session() as db:
        db.get(Trip, 1).starts_at = utcnow() - timedelta(days=3)
        db.commit()
    assert [m["phone"] for m in see(client, ANNA)["members"] if not m["me"]] == [None]


def test_a_declined_person_sees_no_contacts_and_cannot_ask_again(client):
    open_trip(client)
    ask(client, ANNA)
    answer(client, ANNA, "decline")
    assert told(client, ANNA) == (1, [("declined", "rider1")])
    assert see(client, ANNA)["my_status"] == "declined"
    assert ask(client, ANNA).json()["detail"] == "declined"
    assert all(m["phone"] is None for m in see(client, ANNA)["members"])


def test_a_removed_member_loses_the_contacts(client):
    open_trip(client)
    ask(client, ANNA)
    answer(client, ANNA)
    answer(client, ANNA, "decline")
    assert told(client, ANNA)[1][0] == ("removed", "rider1")
    assert see(client, OWNER)["people"] == 1
    assert all(m["phone"] is None for m in see(client, ANNA)["members"])


def test_only_the_owner_decides(client):
    open_trip(client)
    ask(client, ANNA)
    for by in (ANNA, ZARA):
        assert answer(client, ANNA, by=by).status_code == 403
        assert answer(client, ANNA, "decline", by=by).status_code == 403
    assert client.put("/trips/1", json=body(), headers=user(ANNA)).status_code == 403
    assert client.delete("/trips/1", headers=user(ANNA)).status_code == 403
    assert answer(client, OWNER, "decline").status_code == 404  # not themselves
    assert answer(client, ZARA).status_code == 404  # did not ask


def test_everybody_changes_only_their_own_car(client):
    open_trip(client, has_car=True, free_seats=1)
    ask(client, ANNA, has_car=True, free_seats=3)
    car = {"has_car": True, "free_seats": 4}
    assert client.put("/trips/1/car", json=car, headers=user(ANNA)).status_code == 403
    assert client.put("/trips/1/car", json=car, headers=user(ZARA)).status_code == 403
    t = answer(client, ANNA).json()
    assert (t["cars"], t["free_seats"]) == (2, 4)
    t = client.put("/trips/1/car", json={"has_car": False}, headers=user(ANNA)).json()
    # the owner's seat is for Anna now
    assert (t["cars"], t["free_seats"], t["need_seats"]) == (1, 0, 0)
    t = client.put("/trips/1/car", json={"has_car": False}, headers=user(OWNER)).json()
    assert (t["cars"], t["need_seats"]) == (0, 2)
    # seats without a car don't count
    t = client.put("/trips/1/car", json=car | {"has_car": False}, headers=user(OWNER)).json()
    assert t["free_seats"] == 0


def test_a_full_group(client):
    open_trip(client, size=2)
    ask(client, ANNA)
    ask(client, TIMUR)
    answer(client, ANNA)
    assert answer(client, TIMUR).json()["detail"] == "trip_full"
    assert ask(client, ZARA).json()["detail"] == "trip_full"
    assert client.put("/trips/1", json=body(size=2), headers=user(OWNER)).status_code == 200
    client.post("/trips/1/leave", headers=user(ANNA))
    assert told(client, OWNER)[1][0] == ("left", "rider2")
    assert answer(client, TIMUR).json()["people"] == 2


def test_taking_a_request_back(client):
    open_trip(client)
    ask(client, ANNA)
    ask(client, ANNA)  # a second tap
    assert told(client, OWNER)[0] == 1
    assert client.post("/trips/1/leave", headers=user(ANNA)).json()["my_status"] is None
    assert told(client, OWNER) == (0, [])  # nothing left to answer
    assert ask(client, ANNA).json()["my_status"] == "asked"


def test_changes_and_cancelling_are_told(client):
    open_trip(client, size=5)
    ask(client, ANNA)
    answer(client, ANNA)
    ask(client, TIMUR)
    client.put("/trips/1", json=body(size=4, note="Bring chains"), headers=user(OWNER))
    client.put("/trips/1", json=body(size=1), headers=user(OWNER))
    first = see(client, OWNER)
    same = {k: first[k] for k in ("starts_at", "meeting_point", "note")}
    assert client.put("/trips/1", json=same | {"size": 2}, headers=user(OWNER)).status_code == 200
    before = told(client, ANNA)[1]
    moved = same | {"size": 4, "meeting_point": "Yunusobod"}
    client.put("/trips/1", json=moved, headers=user(OWNER))
    assert ("changed", "rider1") in told(client, ANNA)[1]
    assert ("changed", "rider1") in told(client, TIMUR)[1]
    assert before.count(("changed", "rider1")) <= 1
    assert client.delete("/trips/1", headers=user(OWNER)).status_code == 204
    r = client.get("/notifications", headers=user(TIMUR)).json()["items"][0]
    assert (r["kind"], r["open"]) == ("cancelled", False)
    assert client.get("/trips", headers=user(ANNA)).json() == []
    assert client.get("/trips/1", headers=user(ANNA)).status_code == 404
    assert told(client, OWNER)[1] and ("cancelled", "rider1") not in told(client, OWNER)[1]


def test_the_group_cannot_get_smaller_than_its_people(client):
    open_trip(client)
    for uid in (ANNA, TIMUR):
        ask(client, uid)
        answer(client, uid)
    r = client.put("/trips/1", json=body(size=2), headers=user(OWNER))
    assert r.json()["detail"] == "size_too_small"


def test_dates(client):
    assert open_trip(client, starts_at=at(-1)).json()["detail"] == "starts_in_the_past"
    assert open_trip(client, starts_at=at(24 * 300)).json()["detail"] == "too_far_ahead"
    open_trip(client, starts_at=at(1))
    ask(client, ANNA)
    answer(client, ANNA)
    ask(client, TIMUR)
    with database.session() as db:
        db.get(Trip, 1).starts_at = utcnow() - timedelta(hours=2)
        db.commit()
    # on the way: the group still sees it, others don't, and nobody can ask
    assert len(client.get("/trips", headers=user(ANNA)).json()) == 1
    assert client.get("/trips", headers=user(TIMUR)).json() == []
    assert client.get("/trips", headers=GUEST).json() == []
    assert ask(client, ZARA).json()["detail"] == "already_started"


def test_reading_notifications(client):
    open_trip(client)
    ask(client, ANNA)
    answer(client, ANNA)
    assert told(client, ANNA) == (1, [("accepted", "rider1")])
    assert client.post("/notifications/read", headers=user(ANNA)).json()["unread"] == 0
    assert client.get("/notifications", headers=user(ANNA)).json()["items"][0]["read"] is True
    assert client.get("/notifications", headers=GUEST).status_code == 401
    assert told(client, ZARA) == (0, [])


def test_a_request_stays_until_the_owner_answers(client):
    open_trip(client)
    for uid in (ANNA, TIMUR, ZARA):
        ask(client, uid)
    for _ in range(3):  # looking does not close it
        r = client.post("/notifications/read", headers=user(OWNER)).json()
        assert r["unread"] == 3 and r["items"] == []
    see(client, OWNER)
    assert waiting(client) == [(1, ANNA), (1, TIMUR), (1, ZARA)]
    answer(client, ANNA)
    answer(client, TIMUR, "decline")
    assert waiting(client) == [(1, ZARA)]
    client.post("/trips/1/leave", headers=user(ZARA))
    assert waiting(client) == [] and told(client, OWNER)[0] == 0
    assert waiting(client, ANNA) == []  # only the owner is asked


def test_a_request_ends_with_the_trip(client):
    open_trip(client)
    ask(client, ANNA)
    client.post("/internal/moderation/trip/1/block")
    assert waiting(client) == []
    client.post("/internal/moderation/trip/1/restore")
    assert waiting(client) == [(1, ANNA)]
    client.delete("/trips/1", headers=user(OWNER))
    assert waiting(client) == []


def test_a_request_says_when_the_group_is_full(client):
    open_trip(client, size=2)
    ask(client, ANNA)
    ask(client, TIMUR)
    answer(client, ANNA)
    r = client.get("/notifications", headers=user(OWNER)).json()["requests"]
    assert [(x["user_id"], x["full"]) for x in r] == [(TIMUR, True)]


def test_the_owner_cancels_instead_of_leaving(client):
    open_trip(client)
    r = client.post("/trips/1/leave", headers=user(OWNER))
    assert r.json()["detail"] == "owner_cancels"


def test_moderation(client):
    open_trip(client)
    r = client.get("/internal/moderation/trip/1").json()
    assert (r["title"], r["owner_id"], r["live"]) == ("Chilonzor", OWNER, True)
    client.post("/internal/moderation/trip/1/block")
    assert client.get("/trips", headers=user(OWNER)).json() == []
    assert client.get("/trips/1", headers=user(OWNER)).status_code == 404
    client.post("/internal/moderation/trip/1/restore")
    assert len(client.get("/trips").json()) == 1


def test_names_and_cars_without_the_identity_service(client, monkeypatch):

    def down(*_, **__):
        raise ServiceDown("identity")

    monkeypatch.setattr(profiles, "call", down)
    open_trip(client, has_car=True, free_seats=2)
    t = see(client, ANNA)
    assert t["members"][0]["username"] == "rider1" and t["members"][0]["photo"] is None


def test_profiles_are_asked_for_once(client, monkeypatch):
    asked = []

    def answer_(method, url, **kw):
        asked.append(kw["json"]["ids"])
        return [{"id": i} | p for i, p in stored(kw["json"]["ids"]).items()]

    monkeypatch.setattr(profiles, "call", answer_)
    for _ in range(3):
        open_trip(client)
    asked.clear()
    assert len(client.get("/trips", headers=user(ANNA)).json()) == 3
    assert asked == [[1]]
    asked.clear()
    client.get("/trips", headers=GUEST)
    assert asked == []
