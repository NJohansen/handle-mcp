"""REMA 1000 app login: OAuth2 authorization code with PKCE, in the human's browser.

`handle-mcp login rema1000 --app` opens REMA's own login page. The human types the
password there; handle-mcp never sees it and never solves or works around a bot check:
any challenge is shown to the human in the browser window. Only the tokens REMA gives
back are kept, and the refresh token rotates on every renewal (docs/adr/0026).

The flow (public app client id, custom-scheme redirect, token endpoints) follows
mgjuhler/rema1000-dk, MIT: https://github.com/mgjuhler/rema1000-dk
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import secrets
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from handle_mcp.stores import StoreError
from handle_mcp.stores._http import USER_AGENT

log = logging.getLogger(__name__)

API = "https://api.digital.rema1000.dk/api"
CLIENT_ID = "rema1000-app"  # the app's public client id; there is no client secret
REDIRECT_URI = "dk.rema1000.vigo://logincallback"
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json",
    "X-Device": "web",
    "X-Locale": "da",
    "X-Timezone": "Copenhagen/Europe",
}
TIMEOUT = 600  # seconds the human has to log in in the browser window


def pkce_challenge(verifier: str) -> str:
    """S256 code challenge: base64url(SHA-256(verifier)) without padding (RFC 7636)."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def authorize_url(verifier: str, state: str) -> str:
    query = urlencode(
        {
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
            "response_type": "code",
            "code_challenge": pkce_challenge(verifier),
            "code_challenge_method": "S256",
            "scope": "",
            "state": state,
        }
    )
    return f"{API}/oauth2/authorize?{query}"


def callback_code(url: str, state: str) -> str:
    """The authorization code from REMA's redirect, checked against our state.
    The code itself is never logged."""
    parsed = urlparse(url)
    if (parsed.scheme, parsed.netloc, parsed.path) != (
        "dk.rema1000.vigo",
        "logincallback",
        "",
    ):
        raise StoreError("REMA 1000 sendte login et uventet sted hen. API'et kan have ændret sig.")
    params = parse_qs(parsed.query)
    if params.get("error"):
        raise StoreError("REMA 1000 afviste app-login. Prøv igen.")
    if params.get("state") != [state]:
        raise StoreError("REMA 1000-login svarede med en forkert tilstand. Prøv igen.")
    code = params.get("code", [""])[0]
    if not code:
        raise StoreError("REMA 1000-login gav ingen kode. API'et kan have ændret sig.")
    return code


async def capture_callback(url: str) -> str:
    """Open REMA's login page in a browser window and wait for the redirect back.
    The browser profile is ephemeral: nothing is kept after the window closes."""
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise StoreError(
            "App-login kræver den valgfrie app-login-pakke. Installér den med: "
            "uvx --from 'handle-mcp[app-login]@latest' playwright install chromium"
        ) from exc
    found: list[str] = []
    done = asyncio.Event()

    def seen(candidate: str | None) -> None:
        if candidate and candidate.startswith(REDIRECT_URI) and not found:
            found.append(candidate)
            done.set()

    async with async_playwright() as playwright:
        browser = None
        for channel in (None, "chrome", "msedge"):
            try:
                browser = await playwright.chromium.launch(headless=False, channel=channel)
                break
            except Exception as exc:  # noqa: BLE001  a missing browser is the common case
                log.debug("browser launch (%s) failed: %s", channel, type(exc).__name__)
        if browser is None:
            raise StoreError(
                "Kunne ikke åbne en browser til app-login. Installér Chromium med: "
                "uvx --from 'handle-mcp[app-login]@latest' playwright install chromium"
            )
        try:
            context = await browser.new_context()  # ephemeral: no cookies survive
            page = await context.new_page()
            page.on("request", lambda request: seen(request.url))
            page.on("requestfailed", lambda request: seen(request.url))
            page.on("response", lambda response: seen(response.headers.get("location")))
            try:
                await page.goto(url)
            except Exception:  # noqa: BLE001  the redirect to the app scheme fails to load
                if not found:
                    raise StoreError(
                        "Kunne ikke åbne REMA 1000-login i browseren. Prøv igen."
                    ) from None
            try:
                await asyncio.wait_for(done.wait(), TIMEOUT)
            except TimeoutError:
                raise StoreError(
                    "App-login blev ikke gennemført i browseren. Intet er gemt."
                ) from None
        finally:
            await browser.close()
    return found[0]


class RemaAppLoginMixin:
    """App login and renewal. Rema1000Store sets the fields; auth.py keeps the session."""

    _auth: httpx.AsyncClient
    _cookies: dict[str, str]
    _token: str | None
    _failed: str | None
    _auth_method: str

    def _set(self, cookies: dict[str, str], saved_exp: int | None = None) -> None: ...

    async def _capture_callback(self, url: str) -> str:
        return await capture_callback(url)

    async def login_app(self) -> str:
        """Log in on REMA's page in a browser window; keep only the tokens."""
        verifier = secrets.token_urlsafe(64)
        state = secrets.token_urlsafe(32)
        callback = await self._capture_callback(authorize_url(verifier, state))
        code = callback_code(callback, state)
        tokens = await self._token_call(
            "oauth2/token",
            {
                "grant_type": "authorization_code",
                "client_id": CLIENT_ID,
                "redirect_uri": REDIRECT_URI,
                "code": code,
                "code_verifier": verifier,
            },
        )
        if not tokens:
            raise StoreError("REMA 1000 afviste app-login. Prøv igen.")
        self._auth_method = "app"
        self._set(tokens)
        log.info("logged in to REMA 1000 (app login)")
        return self._token or ""

    async def _renew_app(self) -> bool:
        """POST oauth2/token/refresh. The refresh token rotates: the new one replaces
        the old, and the call is never retried (a retry could burn the rotated token)."""
        refresh = self._cookies.get("refresh_token")
        if not refresh:
            return False
        tokens = await self._token_call(
            "oauth2/token/refresh",
            {"grant_type": "refresh_token", "client_id": CLIENT_ID, "refresh_token": refresh},
            refresh_token=refresh,
        )
        if not tokens:
            return False
        tokens.setdefault("refresh_token", refresh)  # REMA may keep the old one valid
        self._set(self._cookies | tokens)
        return True

    async def _token_call(
        self, path: str, body: dict[str, str], refresh_token: str | None = None
    ) -> dict[str, str] | None:
        """One token call. None when REMA refuses a refresh; a refused code exchange
        and a bot check are clear errors. REMA answers 500 for a session that is over,
        so the first 5xx says try again and a second one for the same token refuses."""
        try:
            resp = await self._auth.post(
                f"{API}/{path}", json=body, headers=HEADERS, follow_redirects=False
            )
        except httpx.HTTPError as exc:
            raise StoreError(f"Kan ikke nå REMA 1000 ({type(exc).__name__}).") from exc
        log.info("REMA 1000 %s answered %s", path, resp.status_code)
        if resp.status_code == 202 or "x-amzn-waf-action" in resp.headers:
            raise StoreError(
                "REMA 1000 har sat et bot-tjek på login. handle-mcp omgår det ikke, "
                "så login hos REMA 1000 virker ikke lige nu."
            )
        if resp.status_code >= 500:
            if refresh_token and self._failed != refresh_token:
                self._failed = refresh_token
                raise StoreError(
                    f"REMA 1000 svarer {resp.status_code} ved fornyelse af login. "
                    "Prøv igen om lidt. Sker det igen, så log ind på ny: "
                    "handle-mcp login rema1000 --app"
                )
            if refresh_token:
                return None
            raise StoreError(f"REMA 1000 app-login fejlede ({resp.status_code}).")
        if refresh_token:
            self._failed = None
        if resp.status_code >= 300:
            if refresh_token:
                return None
            raise StoreError(f"REMA 1000 app-login fejlede ({resp.status_code}).")
        try:
            data: Any = resp.json()
        except ValueError:
            data = None
        tokens = data.get("tokens") if isinstance(data, dict) else None
        if not isinstance(tokens, dict):
            tokens = data if isinstance(data, dict) else {}
        out = {
            key: tokens[key]
            for key in ("access_token", "refresh_token")
            if isinstance(tokens.get(key), str) and tokens[key]
        }
        return out if out.get("access_token") else None
