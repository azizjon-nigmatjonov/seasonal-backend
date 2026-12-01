from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from seasonal_common.caller import Caller, internal_headers
from seasonal_common.db import make_engine, utcnow
from seasonal_common.siblings import ServiceDown
from seasonal_content import guide, routes, rules, targets, verdict
from seasonal_content.jobs import tick
from seasonal_content.models import Alert, Article, Base, Complaint, database
from seasonal_content.review import review_waiting
from seasonal_content.verdict import Verdict
from sqlalchemy.pool import StaticPool


@pytest.fixture
def agent(monkeypatch):
    """What the agent will answer; set ``down`` to make it unreachable."""

    class Agent:
        down = False
        answer = Verdict(on_topic=True, title="Amirsoy is open", summary="s", category="news")
        calls: list = []

    a = Agent()
    a.calls = []

    def ask(kind, text, url, resort):
        a.calls.append((kind, text))
        if a.down:
            raise ServiceDown("no agent")
        return a.answer

    monkeypatch.setattr(verdict, "ask_agent", ask)
    return a


@pytest.fixture
def client(agent):
    engine = make_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    database.bind(engine)
    for limit in (routes.submit_limit, routes.comment_limit, routes.complaint_limit):
        limit.reset()
    with TestClient(app_()) as c:
        c.headers.update(internal_headers())
        yield c


def app_():
    from seasonal_content.main import app

    return app


def user(uid, role="user"):
    return Caller(user_id=uid, username=f"rider{uid}", role=role, ip="1.1.1.1").headers()


GUEST = Caller(device_id="phone-1", ip="2.2.2.2").headers()


def send(client, kind="article", headers=GUEST, text="Amirsoy opened the Papa trail today"):
    r = client.post("/submissions", json={"kind": kind, "text": text}, headers=headers)
    assert r.status_code == 202, r.text
    return r.json()


def vote(client, n, value="approve", start=10, article=1):
    for i in range(start, start + n):
        r = client.post(f"/articles/{article}/vote", json={"value": value}, headers=user(i))
        assert r.status_code == 200, r.text
    return r.json()


def end_debate():
    with database.session() as db:
        for a in db.query(Article):
            a.debate_ends_at = utcnow() - timedelta(seconds=1)
        db.commit()
    tick()


# --- articles ---


def test_a_guest_can_send_info_and_follow_it(client):
    sent = send(client)
    r = client.get(f"/submissions/article/{sent['tracking']}").json()
    assert r["status"] == "debate"
    assert client.get("/articles").json()["total"] == 0  # not an article yet
    assert client.get("/debates").json()[0]["title"] == "Amirsoy is open"


def test_the_authors_words_are_kept_exactly(client):
    send(client, text="  The Tango trail is icy after 15:00  ")
    assert client.get("/articles/1").json()["text"] == "The Tango trail is icy after 15:00"


def test_off_topic_never_reaches_people(client, agent):
    agent.answer = Verdict(on_topic=False, reason="This is about football.")
    sent = send(client)
    r = client.get(f"/submissions/article/{sent['tracking']}").json()
    assert (r["status"], r["reason"]) == ("off_topic", "This is about football.")
    assert client.get("/debates").json() == []
    assert client.get("/articles/1").status_code == 404


def test_agent_down_means_wait_not_publish(client, agent):
    agent.down = True
    sent = send(client)
    assert (
        client.get(f"/submissions/article/{sent['tracking']}").json()["status"] == "pending_agent"
    )
    agent.down = False
    review_waiting()  # too soon: backs off
    assert client.get("/debates").json() == []
    with database.session() as db:
        db.get(Article, 1).next_review_at = utcnow()
        db.commit()
    review_waiting()
    assert len(client.get("/debates").json()) == 1


def test_five_approvals_and_a_day_publish(client):
    send(client)
    vote(client, 5)
    tick()
    assert client.get("/articles").json()["total"] == 0  # the day is not over
    end_debate()
    page = client.get("/articles").json()
    assert page["total"] == 1 and page["items"][0]["approvals"] == 5


def test_four_approvals_are_not_enough(client):
    send(client)
    vote(client, 4)
    end_debate()
    assert client.get("/articles").json()["total"] == 0


def test_rejections_win_a_tie(client):
    send(client)
    vote(client, 5)
    vote(client, 5, "reject", start=30)
    end_debate()
    assert client.get("/articles").json()["total"] == 0


def test_one_account_one_vote_that_can_change(client):
    send(client)
    vote(client, 1)
    r = vote(client, 1, "reject")
    assert (r["approvals"], r["rejections"], r["my_vote"]) == (0, 1, "reject")


def test_guests_cannot_vote_and_authors_cannot_vote_for_themselves(client):
    send(client, headers=user(1))
    body = {"value": "approve"}
    assert client.post("/articles/1/vote", json=body, headers=GUEST).status_code == 401
    assert (
        client.post("/articles/1/vote", json=body, headers=user(1)).json()["detail"]
        == "own_content"
    )


def test_no_votes_after_the_debate(client):
    send(client)
    vote(client, 5)
    end_debate()
    r = client.post("/articles/1/vote", json={"value": "reject"}, headers=user(99))
    assert r.json()["detail"] == "debate_closed"


def test_search_works_in_cyrillic_and_escapes_wildcards(client, agent):
    agent.answer = Verdict(on_topic=True, title="Трасса ТАНГО закрыта", category="resort")
    send(client, text="Трасса ТАНГО закрыта до вечера")
    vote(client, 5)
    end_debate()
    assert client.get("/articles", params={"q": "танго"}).json()["total"] == 1
    assert client.get("/articles", params={"q": "%"}).json()["total"] == 0


def test_similar(client):
    send(client)
    assert client.get("/articles/similar", params={"q": "papa trail opened"}).json()[0]["id"] == 1


def test_comments_need_an_account(client):
    send(client)
    body = {"body": "I was there, it is open"}
    assert client.post("/articles/1/comments", json=body, headers=GUEST).status_code == 401
    assert client.post("/articles/1/comments", json=body, headers=user(5)).status_code == 201
    assert client.get("/articles/1/comments").json()[0]["username"] == "rider5"


def test_submissions_are_rate_limited(client):
    for _ in range(5):
        send(client)
    r = client.post(
        "/submissions", json={"kind": "article", "text": "one more about skis"}, headers=GUEST
    )
    assert r.status_code == 429


# --- alerts ---


def test_alert_is_public_at_once_as_unconfirmed(client):
    send(client, "alert")
    a = client.get("/alerts").json()[0]
    assert (a["status"], a["confirmations"], a["needed"]) == ("unconfirmed", 0, 5)


def test_five_people_confirm_an_alert(client):
    send(client, "alert", headers=user(1))
    assert client.post("/alerts/1/confirm", headers=user(1)).status_code == 409
    assert client.post("/alerts/1/confirm", headers=GUEST).status_code == 401
    for i in range(10, 15):
        client.post("/alerts/1/confirm", headers=user(i))
        r = client.post("/alerts/1/confirm", headers=user(i)).json()  # twice counts once
    assert (r["status"], r["confirmations"]) == ("confirmed", 5)


def expire():
    with database.session() as db:
        db.get(Alert, 1).expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    tick()


def test_unconfirmed_alerts_are_not_kept(client):
    send(client, "alert")
    expire()
    assert client.get("/alerts").json() == []
    assert client.get("/alerts", params={"history": True}).json() == []


def test_confirmed_alerts_are_kept(client):
    send(client, "alert")
    for i in range(10, 15):
        client.post("/alerts/1/confirm", headers=user(i))
    expire()
    assert client.get("/alerts").json() == []
    assert len(client.get("/alerts", params={"history": True}).json()) == 1


def test_alert_expiry_is_the_end_of_the_day_in_tashkent():
    noon = datetime(2026, 12, 5, 7, 0, tzinfo=UTC)  # 12:00 in Tashkent
    assert rules.alert_expiry(noon) == datetime(2026, 12, 5, 18, 59, 59, tzinfo=UTC)
    late = datetime(2026, 12, 5, 18, 30, tzinfo=UTC)  # 23:30 in Tashkent
    assert rules.alert_expiry(late) == late + timedelta(hours=6)


# --- complaints ---


def complain(client, uid, kind="alert", target=1):
    return client.post(
        "/complaints",
        json={"target_type": kind, "target_id": target, "reason": "This is not true"},
        headers=user(uid),
    )


def test_five_supporters_block_content_and_the_owner_deletes_it(client):
    send(client, "alert")
    cid = complain(client, 20).json()["id"]
    assert client.get("/complaints").json()[0]["supporters"] == 1
    for i in range(21, 24):
        client.post(f"/complaints/{cid}/vote", json={"support": True}, headers=user(i))
    assert len(client.get("/alerts").json()) == 1  # four: still public
    r = client.post(f"/complaints/{cid}/vote", json={"support": True}, headers=user(24)).json()
    assert r["status"] == "upheld"
    assert client.get("/alerts").json() == []

    assert client.get("/admin/blocked", headers=user(20)).status_code == 403
    boss = user(99, "admin")
    assert len(client.get("/admin/blocked", headers=boss).json()) == 1
    r = client.post(f"/admin/blocked/{cid}/delete", headers=boss)
    assert r.json()["resolution"] == "deleted"
    assert client.get("/admin/blocked", headers=boss).json() == []


def test_restored_content_comes_back_and_cannot_be_blocked_again(client):
    send(client)
    vote(client, 5)
    end_debate()
    cid = complain(client, 20, "article").json()["id"]
    for i in range(21, 25):
        client.post(f"/complaints/{cid}/vote", json={"support": True}, headers=user(i))
    assert client.get("/articles").json()["total"] == 0
    client.post(f"/admin/blocked/{cid}/restore", headers=user(99, "admin"))
    assert client.get("/articles").json()["total"] == 1
    assert complain(client, 30, "article").json()["detail"] == "reviewed_by_admin"


def test_a_contested_complaint_does_not_block(client):
    send(client, "alert")
    cid = complain(client, 20).json()["id"]
    for i in range(40, 46):
        client.post(f"/complaints/{cid}/vote", json={"support": False}, headers=user(i))
    for i in range(21, 25):
        r = client.post(f"/complaints/{cid}/vote", json={"support": True}, headers=user(i))
    assert r.json()["status"] == "open"  # 5 for, 6 against
    with database.session() as db:
        db.get(Complaint, cid).closes_at = utcnow() - timedelta(seconds=1)
        db.commit()
    tick()
    assert client.get("/complaints").json() == []
    assert len(client.get("/alerts").json()) == 1


def test_a_second_complaint_is_a_vote(client):
    send(client, "alert")
    first = complain(client, 20).json()
    again = complain(client, 21).json()
    assert again["id"] == first["id"] and again["supporters"] == 2
    assert complain(client, 20).json()["supporters"] == 2  # same person, once


def test_guests_and_authors_cannot_complain(client):
    send(client, "alert", headers=user(1))
    assert complain(client, 1).json()["detail"] == "own_content"
    body = {"target_type": "alert", "target_id": 1, "reason": "not true"}
    assert client.post("/complaints", json=body, headers=GUEST).status_code == 401


def test_a_listing_is_blocked_in_the_market_service(client, monkeypatch):
    sent = []

    def fake_call(method, url, **kw):
        sent.append((method, url))
        if method == "GET":
            return {"title": "Burton 155", "owner_id": 7, "live": True}
        if len([s for s in sent if s[0] == "POST"]) == 1:
            raise ServiceDown("market restarting")
        return {}

    monkeypatch.setattr(targets, "call", fake_call)
    for i in range(20, 25):
        r = complain(client, i, "listing", 3)
    assert r.json()["status"] == "upheld"
    with database.session() as db:
        assert db.get(Complaint, 1).applied is False
    tick()  # tried again
    with database.session() as db:
        assert db.get(Complaint, 1).applied is True
    assert sent[-1][1].endswith("/internal/moderation/listing/3/block")


# --- guide ---


def test_guide_has_the_ten_official_trails(client):
    trails = client.get("/guide/trails").json()
    assert [t["number"] for t in trails] == list(range(1, 11))
    assert [t["name"] for t in trails if t["level"] == "red"] == [
        "Bravo",
        "Alfa",
        "Tango",
        "Charlie",
    ]
    assert max(trails, key=lambda t: t["gradient_pct"])["name"] == "Tango"


def test_every_guide_fact_has_a_source_and_a_date():
    for name in ("trails", "places", "resorts"):
        for row in guide.load(name):
            assert row["sources"] and row["checked"], row


def test_services_refuse_calls_without_the_internal_token(client):
    r = client.get("/articles", headers={"X-Internal-Token": "x"})
    assert r.status_code == 401
