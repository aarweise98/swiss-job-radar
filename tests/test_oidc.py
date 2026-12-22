from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import importlib
    from app import config
    importlib.reload(config)
    from app import db, main, oidc
    importlib.reload(db); importlib.reload(oidc); importlib.reload(main)
    db.init_db()
    config.OIDC_ISSUER, config.OIDC_CLIENT_ID, config.OIDC_CLIENT_SECRET = "https://login.example", "jr", "s3cret"
    config.BASE_URL = "https://jobs.example"
    meta = {"authorization_endpoint": "https://login.example/authorize", "token_endpoint": "https://login.example/token",
            "userinfo_endpoint": "https://login.example/userinfo", "end_session_endpoint": "https://login.example/logout"}
    monkeypatch.setattr(oidc, "discovery", lambda: meta)
    claims = {"sub": "pocket-1", "email": "aaron@example.ch", "email_verified": True, "name": "Aaron Weise",
              "groups": ["jobradar", "admins"]}
    seen = {}

    def fake_post(url, data=None, timeout=None, auth=None):
        seen["token"] = data
        return httpx.Response(200, json={"access_token": "at", "id_token": "idt"}, request=httpx.Request("POST", url))

    def fake_get(url, headers=None, timeout=None):
        assert headers["Authorization"] == "Bearer at"
        return httpx.Response(200, json=claims, request=httpx.Request("GET", url))
    monkeypatch.setattr(oidc.httpx, "post", fake_post)
    monkeypatch.setattr(oidc.httpx, "get", fake_get)
    c = TestClient(main.app, base_url="https://jobs.example")
    return c, config, claims, seen, db


def _login(c):
    r = c.get("/auth/oidc/start", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("https://login.example/authorize")
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert q["redirect_uri"] == ["https://jobs.example/auth/oidc/callback"] and q["code_challenge_method"] == ["S256"]
    return c.get(f"/auth/oidc/callback?code=abc&state={q['state'][0]}", follow_redirects=False)


def test_oidc_creates_links_and_guards(app_client):
    c, config, claims, seen, db = app_client
    assert "Mit PocketID anmelden" in c.get("/login").text
    # first sign-in creates the account (first user = admin), PKCE verifier is sent
    r = _login(c)
    assert r.headers["location"] == "/jobs" and seen["token"]["code_verifier"]
    assert c.get("/jobs").status_code == 200
    with db.SessionLocal() as s:
        u = s.query(db.User).one()
        assert u.oidc_sub == "pocket-1" and u.is_admin and u.settings["full_name"] == "Aaron Weise"
    # wrong state is refused
    c.cookies.clear()
    c.get("/auth/oidc/start", follow_redirects=False)
    r = c.get("/auth/oidc/callback?code=abc&state=forged", follow_redirects=False)
    assert r.headers["location"] == "/login"
    # group restriction and admin group
    config.OIDC_ALLOWED_GROUP, config.OIDC_ADMIN_GROUP = "jobradar", "staff"
    c.cookies.clear()
    assert _login(c).headers["location"] == "/jobs"
    with db.SessionLocal() as s:
        assert not s.query(db.User).one().is_admin          # not in "staff" → role follows the provider
    claims["groups"] = ["others"]
    c.cookies.clear()
    assert _login(c).headers["location"] == "/login"
    # OIDC only: password form gone, registration closed, local fallback still reachable
    config.OIDC_ONLY = True
    txt = c.get("/login").text
    assert 'name="password"' not in txt and "Konto anlegen" not in txt
    assert 'name="password"' in c.get("/login?lokal=1").text
