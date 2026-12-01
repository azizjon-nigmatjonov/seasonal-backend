import json

import httpx
import jwt
import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from seasonal_common.settings import get_settings
from seasonal_gateway import proxy, session
from seasonal_gateway.main import app

S = get_settings()
AGENT = {"X-Agent-Token": S.agent_token}


def token(uid=7, sv=1, secret=None):
    return jwt.encode({"sub": str(uid), "sv": sv}, secret or S.jwt_secret, algorithm="HS256")


@pytest.fixture
def seen():
    return []


@pytest.fixture
def client(seen):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path == "/internal/users/7/session":
            return httpx.Response(200, json={"username": "rider7", "role": "user", "sv": 1})
        if path.startswith("/internal/"):
            return httpx.Response(404)
        if path == "/auth/login":
            return httpx.Response(200, json={"ok": 1}, headers={"X-Session-Token": token()})
        if path == "/auth/logout":
            return httpx.Response(204, headers={"X-Session-Clear": "1"})
        if path == "/alerts":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 1,
                        "title": "Closed",
                        "text": "Amirsoy closed",
                        "severity": "danger",
                        "resort": "amirsoy",
                        "status": "unconfirmed",
                        "confirmations": 2,
                        "needed": 5,
                        "expires_at": None,
                        "created_at": "2026-12-01T08:00:00Z",
                        "lang": "en",
                        "confirmed_by_me": False,
                        "author": None,
                    }
                ],
            )
        if path == "/guide/trails":
            return httpx.Response(
                200,
                json=[
                    {
                        "number": 9,
                        "name": "Tango",
                        "level": "red",
                        "length_m": 860,
                        "drop_m": 342,
                        "gradient_pct": 40,
                        "desc": {"en": "steep"},
                        "note": None,
                        "sources": [],
                    }
                ],
            )
        if path == "/listings" and request.method == "GET":
            raise httpx.ConnectError("down")
        return httpx.Response(200, json={"path": path, "private": "x"}, headers={"X-Secret": "1"})

    session.forget()
    for limit in (proxy.everyone, proxy.writes, proxy.chat_day):
        limit.reset()
    with TestClient(app, client=("127.0.0.1", 1)) as c:
        app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        yield c


def test_clients_cannot_claim_to_be_somebody(client, seen):
    fake = {"X-User-Id": "1", "X-User-Role": "admin", "X-Internal-Token": "guess"}
    client.get("/api/articles", headers=fake)
    sent = seen[-1].headers
    assert "x-user-id" not in sent and sent["x-user-role"] == "guest"
    assert sent["x-internal-token"] == S.internal_token


def test_cookie_session(client, seen):
    client.cookies.set(S.cookie_name, token())
    client.get("/api/articles")
    assert seen[-1].headers["x-user-id"] == "7"
    client.get("/api/articles")
    checks = [r for r in seen if r.url.path.startswith("/internal")]
    assert len(checks) == 1  # cached


@pytest.mark.parametrize("bad", [token(sv=0), token(secret="x" * 32), token(uid=99), "nonsense"])
def test_bad_sessions_are_guests(client, seen, bad):
    client.cookies.set(S.cookie_name, bad)
    client.get("/api/articles")
    assert seen[-1].headers["x-user-role"] == "guest"


def test_login_sets_a_safe_cookie_and_hides_the_header(client):
    r = client.post("/api/auth/login", json={})
    cookie = next(c for c in r.headers.get_list("set-cookie") if S.cookie_name in c)
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert "x-session-token" not in r.headers
    r = client.post("/api/auth/logout")
    assert any(S.cookie_name + '=""' in c for c in r.headers.get_list("set-cookie"))


def test_internal_paths_are_not_public(client, seen):
    for path in (
        "/api/internal/users/7/session",
        "/api/auth/../internal/x",
        "/api/agent/review",
        "/api/health",
        "/api/auth//x",
    ):
        assert client.get(path).status_code == 404, path


def test_other_sites_cannot_post_with_our_cookie(client):
    r = client.post("/api/submissions", json={}, headers={"Origin": "https://evil.example"})
    assert r.json()["detail"] == "wrong_origin"
    r = client.post("/api/submissions", json={}, headers={"Origin": S.app_url})
    assert r.status_code == 200


def test_forwarded_address(client, seen):
    client.get("/api/articles", headers={"X-Forwarded-For": "6.6.6.6, 9.9.9.9"})
    assert seen[-1].headers["x-client-ip"] == "9.9.9.9"


def test_untrusted_peer_cannot_set_its_address():
    scope = {
        "type": "http",
        "client": ("8.8.8.8", 1),
        "headers": [(b"x-forwarded-for", b"1.2.3.4")],
    }
    assert session.client_ip(Request(scope)) == "8.8.8.8"


def test_device_cookie_is_signed(client, seen):
    client.get("/api/articles")
    client.get("/api/articles")
    device = seen[-1].headers["x-device-id"]
    client.cookies.set(session.DEVICE_COOKIE, "forged")
    client.get("/api/articles")
    assert seen[-1].headers.get("x-device-id") != device


def test_service_down(client):
    assert client.get("/api/listings").status_code == 503


def test_guest_chat_limit_survives_cleared_cookies(client):
    codes = []
    for _ in range(S.chat_per_day_guest * 5 + 1):
        client.cookies.clear()
        proxy.writes.reset()
        codes.append(client.post("/api/agent/chat", json={}).status_code)
    assert codes[S.chat_per_day_guest - 1] == 200
    assert codes[-1] == 429


def test_agent_gets_the_users_token_only_for_signed_in_people(client, seen):
    client.post("/api/agent/chat", json={})
    assert "x-user-token" not in seen[-1].headers
    client.cookies.set(S.cookie_name, token())
    client.post("/api/agent/chat", json={})
    assert seen[-1].headers["x-user-token"] == token()


def test_bearer_is_for_the_agent_only(client, seen):
    bearer = {"Authorization": f"Bearer {token()}"}
    client.get("/api/articles", headers=bearer)
    assert seen[-1].headers["x-user-role"] == "guest"
    client.get("/api/articles", headers=bearer | AGENT | {"X-Client-IP": "5.5.5.5"})
    assert seen[-1].headers["x-user-id"] == "7"
    assert seen[-1].headers["x-client-ip"] == "5.5.5.5"


def gql(client, query, headers=AGENT):
    return client.post("/api/agent/graphql", json={"query": query}, headers=headers)


def test_graphql_is_for_the_agent(client):
    assert gql(client, "{ alerts { title } }", headers={}).status_code == 401


def test_graphql_joins_services_in_one_call(client, seen):
    r = gql(client, "{ alerts { title confirmations } trails { name gradientPct } }").json()
    assert r["data"] == {
        "alerts": [{"title": "Closed", "confirmations": 2}],
        "trails": [{"name": "Tango", "gradientPct": 40}],
    }


def test_graphql_one_service_down_does_not_break_the_rest(client):
    r = gql(client, "{ alerts { title } listings { total } }").json()
    assert "market is not available" in json.dumps(r["errors"])


def test_graphql_limits(client):
    aliases = " ".join(f"a{i}: alerts {{ id }}" for i in range(20))
    assert "errors" in gql(client, f"{{ {aliases} }}").json()


def test_graphql_has_no_writes(client):
    assert "errors" in gql(client, "mutation { x }").json()


def test_our_own_proxies_are_skipped_in_the_chain(monkeypatch):
    monkeypatch.setattr(S, "trusted_proxies", "127.0.0.1,10.20.0.0/16")

    def ip(peer, chain):
        scope = {
            "type": "http",
            "headers": [(b"x-forwarded-for", chain.encode())],
            "client": (peer, 1),
        }
        return session.client_ip(Request(scope))

    assert ip("10.20.0.5", "6.6.6.6, 9.9.9.9, 10.20.0.2") == "9.9.9.9"  # browser, Caddy, website
    assert ip("8.8.8.8", "1.2.3.4") == "8.8.8.8"  # not ours: what it claims is ignored
    assert ip("10.20.0.5", "junk") == "10.20.0.5"


def test_with_an_edge_token_only_the_website_and_the_agent_are_answered(client, seen, monkeypatch):
    monkeypatch.setattr(S, "edge_token", "edge-token-for-tests")
    assert client.get("/api/articles").status_code == 404
    assert client.get("/api/articles", headers={"X-Edge-Token": "wrong"}).status_code == 404
    assert client.get("/health").status_code == 200
    assert client.get("/api/articles", headers=AGENT).status_code == 200
    edge = {"X-Edge-Token": "edge-token-for-tests", "X-Edge-Client-IP": "9.9.9.9"}
    assert client.get("/api/articles", headers=edge).status_code == 200
    assert seen[-1].headers["x-client-ip"] == "9.9.9.9"
    assert "x-edge-token" not in seen[-1].headers


def test_the_edge_address_is_ignored_without_the_token(client, seen):
    client.get("/api/articles", headers={"X-Edge-Client-IP": "9.9.9.9"})
    assert seen[-1].headers["x-client-ip"] != "9.9.9.9"


def test_a_photo_sets_no_cookie(client):
    assert "set-cookie" not in client.get("/api/listings/photos/abc123.webp").headers
    assert "set-cookie" in client.get("/api/articles").headers


def test_answers_are_not_for_shared_caches(client):
    assert client.get("/api/articles").headers["cache-control"] == "private, no-store"
