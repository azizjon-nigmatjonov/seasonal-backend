import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from seasonal_common.caller import Caller, internal_headers
from seasonal_common.db import make_engine
from seasonal_common.settings import get_settings
from seasonal_market import routes
from seasonal_market.main import app
from seasonal_market.models import Base, database
from sqlalchemy.pool import StaticPool

GUEST = Caller(ip="2.2.2.2").headers()


def user(uid):
    return Caller(user_id=uid, username=f"rider{uid}", role="user").headers()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    engine = make_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    database.bind(engine)
    routes.create_limit.reset()
    routes.contact_limit.reset()
    with TestClient(app) as c:
        c.headers.update(internal_headers())
        yield c


def sell(client, uid=1, **extra):
    body = {
        "mode": "sale",
        "category": "snowboard",
        "title": "Burton Custom 158",
        "price_uzs": 3_500_000,
        "phone": "90 123 45 67",
        "condition": "good",
    } | extra
    return client.post("/listings", json=body, headers=user(uid))


def test_selling_needs_an_account_reading_does_not(client):
    assert sell(client).status_code == 201
    r = client.post("/listings", json={}, headers=GUEST)
    assert r.status_code == 401
    assert client.get("/listings", headers=GUEST).json()["total"] == 1


def test_phone_is_shown_on_request_only(client):
    sell(client)
    listed = client.get("/listings").json()["items"][0]
    assert "phone" not in listed
    assert client.post("/listings/1/contact", headers=GUEST).json()["phone"] == "+998901234567"


def test_contacts_cannot_be_collected(client):
    sell(client)
    codes = [client.post("/listings/1/contact", headers=GUEST).status_code for _ in range(31)]
    assert codes[-1] == 429


@pytest.mark.parametrize(
    "bad", [{"phone": "123"}, {"phone": None}, {"price_uzs": 0}, {"category": "car"}]
)
def test_bad_listings(client, bad):
    assert sell(client, **bad).status_code == 422


def test_rent_is_priced_per_day(client):
    assert sell(client, mode="rent", price_uzs=150_000).json()["price_unit"] == "day"


def test_filters(client):
    sell(client)
    sell(client, category="boots", title="Salomon boots 42", price_uzs=900_000)
    sell(client, category="boots", title="Ботинки Nitro", mode="rent", price_uzs=80_000)

    def total(**q):
        return client.get("/listings", params=q).json()["total"]

    assert total(category="boots") == 2
    assert total(mode="rent") == 1
    assert total(max_price=1_000_000) == 2
    assert total(q="ботинки") == 1
    assert total(q="42 salomon") == 1  # any word order
    first = client.get("/listings", params={"sort": "cheap"}).json()["items"][0]
    assert first["price_uzs"] == 80_000


def test_only_the_owner_edits(client):
    sell(client)
    r = client.patch("/listings/1", json={"price_uzs": 1_000}, headers=user(2))
    assert r.status_code == 403
    r = client.patch("/listings/1", json={"status": "closed"}, headers=user(1))
    assert r.json()["status"] == "closed"
    assert client.get("/listings").json()["total"] == 0
    assert client.get("/listings/1", headers=GUEST).status_code == 404
    assert len(client.get("/listings/mine", headers=user(1)).json()) == 1


def test_photo_is_reencoded_without_location(client):
    sell(client)
    img, buf = Image.new("RGB", (3000, 2000), "red"), io.BytesIO()
    exif = Image.Exif()
    exif[0x8825] = {1: "N", 2: (41.0, 18.0, 0.0)}  # GPS
    img.save(buf, "JPEG", exif=exif)
    r = client.post(
        "/listings/1/photos", files={"file": ("a.jpg", buf.getvalue())}, headers=user(1)
    )
    url = r.json()["photos"][0].removeprefix("/api")
    got = client.get(url)
    with Image.open(io.BytesIO(got.content)) as saved:
        assert saved.format == "WEBP" and max(saved.size) == 1600
        assert not dict(saved.getexif())


def test_not_a_photo(client):
    sell(client)
    r = client.post("/listings/1/photos", files={"file": ("a.jpg", b"<svg/>")}, headers=user(1))
    assert r.status_code == 415
    assert client.get("/listings/photos/..%2f..%2fmarket.webp").status_code == 404


def test_moderation(client):
    sell(client)
    assert client.get("/internal/moderation/listing/1").json()["live"] is True
    client.post("/internal/moderation/listing/1/block")
    assert client.get("/listings").json()["total"] == 0
    r = client.patch("/listings/1", json={"status": "active"}, headers=user(1))
    assert r.json()["detail"] == "blocked"  # the owner can't unblock it
    client.post("/internal/moderation/listing/1/restore")
    assert client.get("/listings").json()["total"] == 1


def upload(client, uid=1):
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(buf, "PNG")
    files = {"file": ("a.png", buf.getvalue())}
    r = client.post("/listings/1/photos", files=files, headers=user(uid))
    return r.json()["photos"][-1].removeprefix("/api")


def test_a_photo_goes_when_its_listing_is_blocked_or_deleted(client):
    sell(client)
    url = upload(client)
    assert client.get(url).status_code == 200
    client.post("/internal/moderation/listing/1/block")
    assert client.get(url).status_code == 404
    client.post("/internal/moderation/listing/1/restore")
    assert client.get(url).status_code == 200
    assert client.delete("/listings/1", headers=user(1)).status_code == 204
    assert client.get(url).status_code == 404
    from seasonal_common.photos import photo_dir

    assert not (photo_dir("market") / url.rsplit("/", 1)[1]).exists()
