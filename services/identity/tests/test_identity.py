import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from seasonal_common.caller import Caller, internal_headers
from seasonal_common.db import make_engine
from seasonal_common.photos import photo_dir
from seasonal_common.settings import get_settings
from seasonal_identity import emails, routes
from seasonal_identity.main import app
from seasonal_identity.models import Base, Role, User, database
from sqlalchemy.pool import StaticPool


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    engine = make_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    database.bind(engine)
    for limit in (
        routes.login_limit,
        routes.register_limit,
        routes.register_device_limit,
        routes.recover_limit,
        routes.email_limit,
        routes.photo_limit,
    ):
        limit.reset()
    emails.OUTBOX.clear()
    with TestClient(app) as c:
        c.headers.update(internal_headers())
        yield c


def register(client, username="Aziz_77", password="password123"):
    return client.post("/auth/register", json={"username": username, "password": password})


def as_user(uid, name="Aziz_77", role="user"):
    return Caller(user_id=uid, username=name, role=role).headers()


def test_needs_the_internal_token(client):
    r = client.post("/auth/login", json={}, headers={"X-Internal-Token": "wrong"})
    assert r.status_code == 401


def test_signup_is_two_fields_and_returns_one_recovery_code(client):
    r = register(client)
    assert r.status_code == 201
    assert len(r.json()["recovery_code"].replace("-", "")) == 20
    assert r.headers["x-session-token"]
    # the code itself is never stored
    with database.session() as db:
        assert r.json()["recovery_code"] not in db.get(User, 1).recovery_hash


def test_username_is_unique_whatever_the_case(client):
    register(client)
    assert register(client, "AZIZ_77").json()["detail"] == "username_taken"


@pytest.mark.parametrize("bad", ["ab", "has space", "admin", "_x_", "a" * 25, "имя"])
def test_bad_usernames(client, bad):
    assert register(client, bad).status_code == 422


def test_login(client):
    register(client)
    ok = client.post("/auth/login", json={"username": "aziz_77", "password": "password123"})
    assert ok.status_code == 200
    bad = client.post("/auth/login", json={"username": "aziz_77", "password": "nope"})
    assert bad.status_code == 401
    none = client.post("/auth/login", json={"username": "nobody", "password": "nope"})
    assert none.json() == bad.json()  # same answer for a missing account


def test_login_is_rate_limited(client):
    register(client)
    codes = [
        client.post("/auth/login", json={"username": "aziz_77", "password": "x"}).status_code
        for _ in range(11)
    ]
    assert codes[-1] == 429


def test_recovery_code_works_once_and_signs_out_everywhere(client):
    code = register(client).json()["recovery_code"]
    body = {"username": "aziz_77", "recovery_code": code.lower().replace("-", " ")}
    r = client.post("/auth/recover", json={**body, "new_password": "brand-new-1"})
    assert r.status_code == 200 and r.json()["recovery_code"] != code
    assert client.get("/internal/users/1/session").json()["sv"] == 2
    again = client.post("/auth/recover", json={**body, "new_password": "brand-new-2"})
    assert again.json()["detail"] == "invalid_recovery"
    ok = client.post("/auth/login", json={"username": "aziz_77", "password": "brand-new-1"})
    assert ok.status_code == 200


def test_recover_does_not_say_whether_the_account_exists(client):
    register(client)
    body = {"recovery_code": "AAAAA-AAAAA-AAAAA-AAAAA", "new_password": "brand-new-1"}
    a = client.post("/auth/recover", json={"username": "aziz_77", **body})
    b = client.post("/auth/recover", json={"username": "ghost", **body})
    assert a.status_code == b.status_code == 400 and a.json() == b.json()


def test_reset_link_only_after_the_email_is_verified(client):
    register(client)
    h = as_user(1)
    set_mail = {"email": "A@Example.com", "password": "password123"}
    assert (
        client.post("/auth/email", json={**set_mail, "password": "no"}, headers=h).status_code
        == 401
    )
    assert client.post("/auth/email", json=set_mail, headers=h).json()["email_verified"] is False
    verify = emails.OUTBOX[-1]["text"].split("token=")[1].split()[0]

    client.post("/auth/forgot", json={"identifier": "aziz_77"})
    assert len(emails.OUTBOX) == 1  # not verified yet: nothing sent

    assert client.post("/auth/email/verify", json={"token": verify}).status_code == 200
    assert client.post("/auth/forgot", json={"identifier": "a@example.com"}).json() == {"ok": True}
    token = emails.OUTBOX[-1]["text"].split("token=")[1].split()[0]
    reset = {"token": token, "new_password": "brand-new-1"}
    assert client.post("/auth/reset", json=reset).status_code == 200
    assert client.post("/auth/reset", json=reset).status_code == 400  # single use


def test_verify_link_for_an_old_address_does_not_verify_the_new_one(client):
    register(client)
    h = as_user(1)
    client.post(
        "/auth/email", json={"email": "a@example.com", "password": "password123"}, headers=h
    )
    old = emails.OUTBOX[-1]["text"].split("token=")[1].split()[0]
    client.post(
        "/auth/email", json={"email": "b@example.com", "password": "password123"}, headers=h
    )
    assert client.post("/auth/email/verify", json={"token": old}).status_code == 400


def test_forgot_never_reveals_accounts(client):
    assert client.post("/auth/forgot", json={"identifier": "ghost"}).json() == {"ok": True}


def test_blocking_a_user(client):
    register(client)
    register(client, "boss")
    with database.session() as db:
        db.get(User, 2).role = Role.admin
        db.commit()
    assert client.post("/auth/users/1/block?blocked=true", headers=as_user(1)).status_code == 403
    admin = as_user(2, "boss", "admin")
    assert client.post("/auth/users/1/block?blocked=true", headers=admin).status_code == 200
    assert client.get("/internal/users/1/session").status_code == 404
    r = client.post("/auth/login", json={"username": "aziz_77", "password": "password123"})
    assert r.json()["detail"] == "account_blocked"


def test_one_phone_makes_three_accounts_an_hour_but_a_shared_ip_makes_more(client):
    def join(name, device):
        h = Caller(ip="7.7.7.7", device_id=device).headers()
        body = {"username": name, "password": "password123"}
        return client.post("/auth/register", json=body, headers=h).status_code

    assert [join(f"one_{n}", "phone") for n in range(4)] == [201, 201, 201, 429]
    assert join("one_0", "phone_b") == 409  # a taken name
    assert [join(f"two_{n}", f"phone{n}") for n in range(8)] == [201] * 8


def test_me_of_a_guest_is_null(client):
    r = client.get("/auth/me", headers=Caller().headers())
    assert (r.status_code, r.json()) == (200, None)
    register(client)
    assert client.get("/auth/me", headers=as_user(1)).json()["username"] == "Aziz_77"
    assert client.get("/auth/me", headers=as_user(99)).status_code == 401


def test_contacts_are_written_in_one_way_and_can_be_removed(client):
    register(client)
    me = as_user(1)
    body = {"phone": "90 123 45 67", "telegram": "https://t.me/aziz_rides"}
    r = client.put("/auth/profile", json=body, headers=me).json()
    assert (r["phone"], r["telegram"]) == ("+998901234567", "aziz_rides")
    assert client.get("/auth/me", headers=me).json()["phone"] == "+998901234567"
    r = client.put("/auth/profile", json={"phone": "", "telegram": None}, headers=me).json()
    assert (r["phone"], r["telegram"]) == (None, None)


@pytest.mark.parametrize("bad", [{"phone": "12345"}, {"telegram": "a b"}, {"telegram": "имя"}])
def test_bad_contacts(client, bad):
    register(client)
    r = client.put("/auth/profile", json=bad, headers=as_user(1))
    assert r.status_code == 422 and r.json()["detail"][0]["loc"][-1] == next(iter(bad))


def upload(client, uid, color="red"):
    img, buf = Image.new("RGB", (1200, 900), color), io.BytesIO()
    img.save(buf, "JPEG")
    files = {"file": ("a.jpg", buf.getvalue())}
    return client.post("/auth/photo", files=files, headers=as_user(uid))


def test_a_photo_is_for_people_with_an_account(client):
    register(client)
    register(client, "Other_1")
    first = upload(client, 1).json()["photo"].removeprefix("/api")
    r = client.get(first, headers=as_user(2))
    assert r.headers["cache-control"] == "private, max-age=600"
    with Image.open(io.BytesIO(r.content)) as saved:
        assert saved.format == "WEBP" and max(saved.size) == 512
    assert client.get(first, headers=Caller().headers()).status_code == 401
    # a new photo replaces the file, and removing deletes it
    second = upload(client, 1, "blue").json()["photo"].removeprefix("/api")
    assert client.get(first, headers=as_user(2)).status_code == 404
    assert len(list(photo_dir("identity").iterdir())) == 1
    with database.session() as db:
        db.get(User, 1).is_blocked = True
        db.commit()
    assert client.get(second, headers=as_user(2)).status_code == 404
    with database.session() as db:
        db.get(User, 1).is_blocked = False
        db.commit()
    assert client.delete("/auth/photo", headers=as_user(1)).json()["photo"] is None
    assert not list(photo_dir("identity").iterdir())


def test_experience_and_hobbies(client):
    register(client)
    body = {"ski_years": 5, "snowboard_years": 0, "hobbies": "  Climbing, chess "}
    r = client.put("/auth/profile", json=body, headers=as_user(1)).json()
    assert (r["ski_years"], r["snowboard_years"], r["hobbies"]) == (5, 0, "Climbing, chess")
    assert (
        client.put("/auth/profile", json={"hobbies": " "}, headers=as_user(1)).json()
        | {
            "hobbies": None,
            "ski_years": None,
        }
        == client.get("/auth/me", headers=as_user(1)).json()
    )
    for bad in ({"ski_years": 81}, {"snowboard_years": -1}, {"hobbies": "x" * 201}):
        assert client.put("/auth/profile", json=bad, headers=as_user(1)).status_code == 422


def test_profiles_for_other_services(client):
    register(client)
    client.put("/auth/profile", json={"phone": "901234567"}, headers=as_user(1))
    r = client.post("/internal/profiles", json={"ids": [1, 7]}).json()
    assert [(p["id"], p["phone"]) for p in r] == [(1, "+998901234567")]
    wrong = {"X-Internal-Token": "wrong"}
    assert client.post("/internal/profiles", json={"ids": [1]}, headers=wrong).status_code == 401


def test_profile_and_photo_need_an_account(client):
    guest = Caller().headers()
    assert client.put("/auth/profile", json={}, headers=guest).status_code == 401
    assert client.delete("/auth/photo", headers=guest).status_code == 401
    assert client.post("/auth/photo", files={"file": ("a", b"x")}, headers=guest).status_code == 401
