"""REMA 1000 app login (OAuth2 + PKCE) and app-session renewal. No network, no browser."""

import base64
import json
import logging
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from handle_mcp.stores import StoreError
from handle_mcp.stores.rema1000 import Rema1000Store, app_login, auth

NOW = datetime(2026, 12, 29, 17, tzinfo=UTC)


def jwt(exp: datetime, sub: int = 4242) -> str:
    def part(d: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")

    return f"{part({'alg': 'none'})}.{part({'sub': str(sub), 'exp': int(exp.timestamp())})}.sig"


class TokenSite:
    """oauth2/token and oauth2/token/refresh, answering as REMA's app backend does."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.access = jwt(NOW + timedelta(hours=1))
        self.renewed = jwt(NOW + timedelta(hours=2))
        self.exchange_status = 200
        self.refresh_statuses: list[int] = []
        self.rotate = True

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if req.url.path == "/api/oauth2/token":
            if self.exchange_status != 200:
                return httpx.Response(self.exchange_status, json={"message": "nej"})
            return httpx.Response(
                200,
                json={"tokens": {"access_token": self.access, "refresh_token": "refresh-1"}},
            )
        if req.url.path == "/api/oauth2/token/refresh":
            status = self.refresh_statuses.pop(0) if self.refresh_statuses else 200
            if status != 200:
                return httpx.Response(status)
            tokens = {"access_token": self.renewed}
            if self.rotate:
                tokens["refresh_token"] = "refresh-2"
            return httpx.Response(200, json={"tokens": tokens})
        if req.url.path == "/api/auth/refresh":
            return httpx.Response(500)  # the web refresh must never be called for app sessions
        return httpx.Response(404)


@pytest.fixture
def site():
    return TokenSite()


@pytest.fixture
def store(site):
    s = Rema1000Store(auth=httpx.AsyncClient(transport=httpx.MockTransport(site.handle)))
    s._now = lambda: NOW
    return s


@pytest.fixture
def saved(monkeypatch):
    """A saved app session, and a recorder for save_session."""
    state = {
        "login": {
            "email": "a@example.com",
            "session": {
                "access_token": jwt(NOW - timedelta(minutes=5)),
                "refresh_token": "refresh-1",
                "auth_method": "app",
                "store_ids": "123,456",
            },
        },
        "saves": [],
    }
    monkeypatch.setattr(auth, "load_login", lambda _name: state["login"])
    monkeypatch.setattr(
        auth,
        "save_session",
        lambda _name, email, session: state["saves"].append((email, session)),
    )
    return state


def test_pkce_challenge_is_the_rfc_7636_vector():
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert app_login.pkce_challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_authorize_url_carries_the_challenge_never_the_verifier():
    url = app_login.authorize_url("the-verifier", "the-state")
    parsed = urlparse(url)
    assert (parsed.scheme, parsed.netloc, parsed.path) == (
        "https",
        "api.digital.rema1000.dk",
        "/api/oauth2/authorize",
    )
    params = parse_qs(parsed.query)
    assert params["client_id"] == ["rema1000-app"]
    assert params["redirect_uri"] == ["dk.rema1000.vigo://logincallback"]
    assert params["response_type"] == ["code"]
    assert params["code_challenge"] == [app_login.pkce_challenge("the-verifier")]
    assert params["code_challenge_method"] == ["S256"]
    assert params["state"] == ["the-state"]
    assert "the-verifier" not in url


@pytest.mark.parametrize(
    "url",
    [
        "dk.rema1000.vigo://logincallback?code=c&state=wrong",
        "dk.rema1000.vigo://logincallback?error=access_denied&state=s",
        "dk.rema1000.vigo://logincallback?state=s",
        "https://logincallback?code=c&state=s",
        "dk.rema1000.vigo://other?code=c&state=s",
    ],
)
def test_callback_is_checked(url):
    with pytest.raises(StoreError):
        app_login.callback_code(url, "s")


def test_callback_code_is_read():
    assert app_login.callback_code("dk.rema1000.vigo://logincallback?code=c1&state=s", "s") == "c1"


async def test_login_app_exchanges_the_code_and_keeps_only_tokens(store, site, monkeypatch):
    seen = {}

    async def capture(url: str) -> str:
        seen["url"] = url
        state = parse_qs(urlparse(url).query)["state"][0]
        return f"dk.rema1000.vigo://logincallback?code=the-code&state={state}"

    monkeypatch.setattr(store, "_capture_callback", capture)
    assert await store.login_app() == site.access
    body = json.loads(site.requests[0].content)
    assert body["grant_type"] == "authorization_code"
    assert body["client_id"] == "rema1000-app"
    assert body["redirect_uri"] == "dk.rema1000.vigo://logincallback"
    assert body["code"] == "the-code"
    challenge = parse_qs(urlparse(seen["url"]).query)["code_challenge"][0]
    assert app_login.pkce_challenge(body["code_verifier"]) == challenge
    session = store.session()
    assert session["auth_method"] == "app"
    assert session["refresh_token"] == "refresh-1"
    assert not {"api_session", "AWSALB", "AWSALBCORS"} & session.keys()


async def test_refused_exchange_saves_nothing(store, site, monkeypatch):
    site.exchange_status = 400

    async def capture(url: str) -> str:
        state = parse_qs(urlparse(url).query)["state"][0]
        return f"dk.rema1000.vigo://logincallback?code=the-code&state={state}"

    monkeypatch.setattr(store, "_capture_callback", capture)
    with pytest.raises(StoreError, match="app-login"):
        await store.login_app()
    assert store.session() is None


async def test_saved_app_session_is_used_without_renewal(store, site, saved):
    saved["login"]["session"]["access_token"] = jwt(NOW + timedelta(hours=1))
    assert await store._bearer() == saved["login"]["session"]["access_token"]
    assert site.requests == []
    assert store._stores == "123,456"


async def test_expired_app_token_renews_and_rotates(store, site, saved):
    assert await store._bearer() == site.renewed
    assert [r.url.path for r in site.requests] == ["/api/oauth2/token/refresh"]
    body = json.loads(site.requests[0].content)
    assert body == {
        "grant_type": "refresh_token",
        "client_id": "rema1000-app",
        "refresh_token": "refresh-1",
    }
    email, session = saved["saves"][0]
    assert email == "a@example.com"
    assert session["refresh_token"] == "refresh-2"  # rotated, and saved
    assert session["auth_method"] == "app"
    assert session["store_ids"] == "123,456"
    assert not {"api_session", "AWSALB", "AWSALBCORS"} & session.keys()


async def test_renewal_without_rotation_keeps_the_refresh_token(store, site, saved):
    site.rotate = False
    assert await store._bearer() == site.renewed
    assert saved["saves"][0][1]["refresh_token"] == "refresh-1"


async def test_refused_refresh_says_log_in_with_app(store, site, saved):
    site.refresh_statuses = [401]
    with pytest.raises(StoreError, match=r"login rema1000 --app"):
        await store._bearer()


async def test_two_refresh_5xx_in_a_row_mean_the_session_is_over(store, site, saved):
    site.refresh_statuses = [500, 500]
    with pytest.raises(StoreError, match="Prøv igen om lidt"):
        await store._bearer()
    assert len(site.requests) == 1  # never retried within the call
    with pytest.raises(StoreError, match=r"login rema1000 --app"):
        await store._bearer()
    assert len(site.requests) == 2


async def test_another_process_renewed_first_is_taken(store, site, saved):
    store._set(saved["login"]["session"])
    fresh = jwt(NOW + timedelta(hours=1))
    saved["login"]["session"] = {
        "access_token": fresh,
        "refresh_token": "refresh-2",
        "auth_method": "app",
        "store_ids": "123,456",
    }
    assert await store._bearer(force=True, used=jwt(NOW - timedelta(minutes=5))) == fresh
    assert site.requests == []  # the spent refresh token was not used again


async def test_logs_hold_no_code_verifier_or_tokens(store, site, saved, monkeypatch, caplog):
    async def capture(url: str) -> str:
        state = parse_qs(urlparse(url).query)["state"][0]
        return f"dk.rema1000.vigo://logincallback?code=secret-code&state={state}"

    monkeypatch.setattr(store, "_capture_callback", capture)
    with caplog.at_level(logging.DEBUG):
        await store.login_app()
        store._until = NOW  # force a renewal on the next call
        saved["login"]["session"] = store.session()
        await store._bearer()
    text = caplog.text
    for secret in ("secret-code", "refresh-1", "refresh-2", site.access, site.renewed):
        assert secret not in text
