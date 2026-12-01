import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from seasonal_common.caller import Caller, internal_headers
from seasonal_common.db import make_engine
from seasonal_common.settings import get_settings
from seasonal_community import routes
from seasonal_community.main import app
from seasonal_community.models import Base, database
from sqlalchemy.pool import StaticPool

GUEST = Caller(ip="2.2.2.2").headers()


def user(uid, role="user"):
    return Caller(user_id=uid, username=f"rider{uid}", role=role).headers()


@pytest.fixture
def client():
    engine = make_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    database.bind(engine)
    routes.contact_limit.reset()
    routes.create_limit.reset()
    with TestClient(app) as c:
        c.headers.update(internal_headers())
        yield c


def profile(client, uid=1, **extra):
    body = {
        "name": "Sample Instructor",
        "disciplines": ["snowboard"],
        "languages": ["uz", "ru"],
        "experience_years": 6,
        "phone": "+998 90 123 45 67",
        "hourly_uzs": 500_000,
        "prices": [{"title": "Group", "hours": 2, "people": 4, "price_uzs": 1_200_000}],
    } | extra
    return client.put("/instructors/me", json=body, headers=user(uid))


def test_instructor_profile_and_contact(client):
    assert profile(client).status_code == 200
    listed = client.get("/instructors", headers=GUEST).json()["items"][0]
    assert listed["hourly_uzs"] == 500_000 and listed["rating"] is None
    assert "phone" not in listed
    r = client.post("/instructors/1/contact", headers=GUEST)
    assert r.json()["phone"] == "+998901234567"


def test_saving_twice_edits_the_same_profile(client):
    profile(client)
    profile(client, hourly_uzs=600_000)
    page = client.get("/instructors").json()
    assert page["total"] == 1 and page["items"][0]["hourly_uzs"] == 600_000


def test_only_the_owner_reads_the_contacts_without_asking(client):
    profile(client)
    assert client.get("/instructors/me", headers=user(1)).json()["phone"] == "+998901234567"
    assert client.get("/instructors/me", headers=user(2)).json() is None
    assert "phone" not in client.get("/instructors/1", headers=user(1)).json()


def test_reviews(client):
    profile(client)
    body = {"stars": 5, "text": "Patient"}
    assert client.put("/instructors/1/reviews", json=body, headers=GUEST).status_code == 401
    assert client.put("/instructors/1/reviews", json=body, headers=user(1)).status_code == 409
    client.put("/instructors/1/reviews", json=body, headers=user(2))
    client.put("/instructors/1/reviews", json={"stars": 4}, headers=user(3))
    client.put("/instructors/1/reviews", json={"stars": 3}, headers=user(3))  # changed
    got = client.get("/instructors/1").json()
    assert (got["rating"], got["reviews_count"]) == (4.0, 2)


def test_one_perfect_review_does_not_top_many_good_ones(client):
    profile(client, 1, name="Many")
    profile(client, 2, name="Single")
    for uid in range(10, 30):
        client.put("/instructors/1/reviews", json={"stars": 5 if uid % 4 else 4}, headers=user(uid))
    client.put("/instructors/2/reviews", json={"stars": 5}, headers=user(10))
    assert client.get("/instructors").json()["items"][0]["name"] == "Many"


def test_filters(client):
    profile(client, 1)
    profile(client, 2, disciplines=["ski"], hourly_uzs=300_000, availability="busy")
    assert client.get("/instructors", params={"discipline": "ski"}).json()["total"] == 1
    assert client.get("/instructors", params={"max_hourly": 400_000}).json()["total"] == 1
    assert client.get("/instructors", params={"available": True}).json()["total"] == 1


def test_only_an_admin_verifies(client):
    profile(client)
    assert client.post("/instructors/1/verify?verified=true", headers=user(1)).status_code == 403
    r = client.post("/instructors/1/verify?verified=true", headers=user(9, "admin"))
    assert r.json()["verified"] is True


def test_moderation(client):
    profile(client)
    assert client.get("/internal/moderation/instructor/1").json()["live"] is True
    client.post("/internal/moderation/instructor/1/block")
    assert client.get("/instructors").json()["total"] == 0
    assert profile(client).json()["detail"] == "blocked"
    client.post("/internal/moderation/instructor/1/restore")
    assert client.get("/instructors").json()["total"] == 1


def test_an_old_or_blocked_instructor_photo_is_not_public(client, tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    profile(client)

    def upload(color):
        buf = io.BytesIO()
        Image.new("RGB", (40, 30), color).save(buf, "PNG")
        files = {"file": ("a.png", buf.getvalue())}
        r = client.post("/instructors/me/photo", files=files, headers=user(1))
        return r.json()["photo"].removeprefix("/api")

    first, second = upload("red"), upload("blue")
    assert client.get(first).status_code == 404
    assert client.get(second).status_code == 200
    client.post("/internal/moderation/instructor/1/block")
    assert client.get(second).status_code == 404
    client.post("/internal/moderation/instructor/1/restore")
    assert client.get(second).status_code == 200
    client.delete("/instructors/me", headers=user(1))
    assert client.get(second).status_code == 404
