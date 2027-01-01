"""Netto+ login: OAuth2 authorization code with PKCE, on Salling Group's own page.

The human logs in in their browser; handle-mcp never sees the password. Only the
tokens are saved (docs/adr/0003, docs/adr/0027). The app-identifying headers below
are the protocol the customer-program backend expects; the User-Agent stays
handle-mcp's own honest name (docs/adr/0021). Calls are few and sequential: a
human pace, no polling.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
import sys
import uuid
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from handle_mcp.stores import StoreError, load_login, save_session
from handle_mcp.stores._http import USER_AGENT, request

NAME = "Netto"
IDP = "https://idp.dsgapps.dk"
LOGIN_PAGE = "https://p-idp.dsgapps.dk/apps"
CLUB = "https://p-club.dsgapps.dk"
CLIENT_ID = "customer-program"
TENANT_ID = "4"  # Netto in the customer program (Bilka and føtex are other tenants)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _expired() -> StoreError:
    return StoreError("Login til netto er udløbet. Kør i en terminal: handle-mcp login netto --app")


def _ask(text: str) -> str:
    sys.stderr.write(text)
    sys.stderr.flush()
    return sys.stdin.readline().strip()


def _say(text: str) -> None:
    sys.stderr.write(text + "\n")


def login_url(email_or_phone: str, verifier: str, nonce: str) -> str:
    """The login page the human opens. `emailOrPhone` is required by the page:
    the app collects it before showing the WebView."""
    challenge = _b64(hashlib.sha256(verifier.encode()).digest())
    query = urlencode(
        {
            "clientId": CLIENT_ID,
            "tenantId": TENANT_ID,
            "channel": "CustomerProgram",
            "clientFlow": "gigya",
            "nonce": nonce,
            "clientTraceId": str(uuid.uuid4()),
            "emailOrPhone": email_or_phone,
            "code_challenge_method": "S256",
            "code_challenge": challenge,
        }
    )
    return f"{LOGIN_PAGE}?{query}"


def code_from_callback(url: str) -> str:
    """The authorization code from the URL the browser ends on. It sits in the
    fragment, not the query. Only the code is taken; an id_token in the same URL
    is ignored, and the human is told to send the code alone."""
    parsed = urlparse(url.strip())
    for part in (parsed.fragment, parsed.query, url.strip()):  # or just "code=…" pasted alone
        code = (parse_qs(part).get("code") or [""])[0]
        if code:
            return code
    if url.strip() and "=" not in url and "/" not in url:  # the code alone
        return url.strip()
    raise StoreError("Ingen code= i den indsatte URL. Kopiér hele adressen efter login.")


def share_from_link(link: str) -> tuple[str, str]:
    """(sharedListId, shareCode) from a Netto+ share link, after redirects.
    The short link https://l.netto.dk/<code> resolves to a URL carrying both."""
    parsed = urlparse(link.strip())
    params = parse_qs(parsed.query)
    shared = (params.get("sharedListId") or params.get("id") or [""])[0]
    code = (params.get("shareCode") or [""])[0]
    return shared, code


class NettoAuthMixin:
    """Tokens, refresh and the club backend. Needs `_client` from the store."""

    name: str
    _client: httpx.AsyncClient
    _session: dict[str, str] | None
    _email: str
    _auth_lock: asyncio.Lock

    def session(self) -> dict[str, str] | None:
        return dict(self._session) if self._session else None

    async def _token_call(self, form: dict[str, str]) -> dict[str, Any]:
        """One token call, never retried: a refresh token may rotate, and spending
        it twice can kill the session."""
        try:
            resp = await self._client.post(
                f"{IDP}/token",
                data=form,
                headers={"User-Agent": USER_AGENT},
            )
        except httpx.HTTPError as exc:
            raise StoreError(f"Netto-login svarer ikke ({type(exc).__name__}).") from exc
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if resp.status_code != 200 or not isinstance(data, dict) or not data.get("access_token"):
            if form.get("grant_type") == "refresh_token" and resp.status_code in (400, 401):
                raise _expired()  # only a refusal is an expired login, not a 429/503
            raise StoreError(
                f"Netto-login svarer {resp.status_code}. Prøv igen om lidt"
                + (
                    "."
                    if form.get("grant_type") == "refresh_token"
                    else ": handle-mcp login netto --app"
                )
            )
        return data

    def _keep(self, data: dict[str, Any]) -> None:
        session = dict(self._session or {})
        for key in ("access_token", "refresh_token", "id_token"):
            if isinstance(data.get(key), str) and data[key]:
                session[key] = data[key]
        session.setdefault("application_id", str(uuid.uuid4()))
        self._session = session

    async def login_app(self) -> str:
        """`handle-mcp login netto --app`: the human logs in on Salling's page,
        pastes the callback address back, and may paste a share link from the
        Netto+ app so the cart is their real list. Returns the email label."""
        email = _ask("Email eller telefonnummer til Netto+: ")
        if not email:
            raise StoreError("Email skal udfyldes. Intet er gemt.")
        verifier = _b64(secrets.token_bytes(64))
        nonce = secrets.token_urlsafe(16)
        _say("Åbn denne adresse i din browser og log ind på Netto+ (kodeordet skriver")
        _say("du kun på Salling Groups egen side, aldrig her):")
        _say(login_url(email, verifier, nonce))
        pasted = _ask("Indsæt adressen, du ender på (kun code=…-delen er nok, og sikrest på Mac): ")
        code = code_from_callback(pasted)
        data = await self._token_call(
            {
                "code": code,
                "grant_type": "authorization_code",
                "code_verifier": verifier,
                "client_id": CLIENT_ID,
            }
        )
        self._email = email
        self._session = {"application_id": str(uuid.uuid4())}
        self._keep(data)
        _say(
            "I Netto+ appen: Indkøbsliste → Del. Indsæt delelinket, så kurven er din "
            "rigtige liste (tom = en ny liste, som du kan dele fra appen senere)."
        )
        link = _ask("Delelink (tom = spring over): ")
        if link:
            await self._subscribe(link)
        else:
            await self._share()
        return email

    async def _subscribe(self, link: str) -> None:
        """Join the human's shared list. The short link is followed once, by hand,
        so no session header ever rides to another host."""
        shared, code = share_from_link(link)
        if not (shared and code):
            try:
                resp = await self._client.get(
                    link, headers={"User-Agent": USER_AGENT}, follow_redirects=True
                )
            except httpx.HTTPError as exc:
                raise StoreError(f"Delelinket svarer ikke ({type(exc).__name__}).") from exc
            shared, code = share_from_link(str(resp.url))
        if not (shared and code):
            raise StoreError("Delelinket gav ingen liste. Del listen igen i Netto+ appen.")
        await self._club(
            "api/cp/shoppingList/login",
            {"applicationId": self._app_id(), "shareCode": code},
        )
        await self._club(
            "api/cp/shoppingList/subscribe",
            {
                "applicationId": self._app_id(),
                "sharedListId": shared,
                "shareCode": code,
                "merge": False,
            },
        )
        assert self._session is not None
        self._session["shared_list_id"] = shared
        self._session["share_code"] = code

    async def _share(self) -> None:
        """No share link: the backend makes (or returns) this login's own list."""
        data = await self._club("api/cp/shoppingList/share", {"applicationId": self._app_id()})
        shared = data.get("sharedListId")
        if not isinstance(shared, str) or not shared:
            raise StoreError("Netto gav ingen indkøbsliste. API'et kan have ændret sig.")
        assert self._session is not None
        self._session["shared_list_id"] = shared
        if isinstance(data.get("shareCode"), str):
            self._session["share_code"] = data["shareCode"]

    def _app_id(self) -> str:
        assert self._session is not None
        return self._session.setdefault("application_id", str(uuid.uuid4()))

    def _headers(self) -> dict[str, str]:
        session = self._session or {}
        sub = ""
        try:  # the id_token's subject, only for the x-idpid header the backend wants
            payload = session.get("id_token", "").split(".")[1]
            payload += "=" * (-len(payload) % 4)
            sub = json.loads(base64.urlsafe_b64decode(payload)).get("sub", "")
        except Exception:  # noqa: BLE001  a header, never a reason to fail
            sub = ""
        return {
            "Authorization": f"Bearer {session.get('access_token', '')}",
            "x-id_token": f"Bearer {session.get('id_token', '')}",
            "x-idpid": sub,
            "X-tenantAlias": "TID-2Y7JRG",
            "X-ClientAppName": "CustomerProgram-android",
            "X-ClientTraceId": str(uuid.uuid4()),
            "X-OperationTraceId": "OT-" + secrets.token_hex(8),
        }

    def _load_saved(self) -> bool:
        """Take the saved login when it holds another refresh token than memory:
        another handle-mcp may have logged in or refreshed first, and Netto
        rotates the refresh token, so ours would be spent. Env vars never count
        for Netto (no password login here), so they cannot hide a saved login."""
        try:
            login = load_login(self.name, env=False)
        except StoreError:
            return False
        session = login.get("session")
        if not isinstance(session, dict) or not session.get("access_token"):
            return False
        if self._session and session.get("refresh_token") == self._session.get("refresh_token"):
            return False
        self._email = login["email"]
        self._session = {str(k): str(v) for k, v in session.items()}
        return True

    async def _ensure(self) -> dict[str, str]:
        """The saved session, loaded once. Search needs no login; the list does."""
        async with self._auth_lock:
            if self._session is None and not self._load_saved():
                raise StoreError(
                    "Netto-login mangler. Kør i en terminal: handle-mcp login netto --app"
                )
            assert self._session is not None
            return self._session

    async def _refresh(self, used: str | None = None) -> None:
        """Refresh once, under the lock: parallel calls with an expired token
        must not both spend the same rotating refresh token. `used` is the
        access token that just got a 401; if it has already changed (another
        call or another process refreshed), there is nothing to do."""
        async with self._auth_lock:
            if self._session is None:
                self._load_saved()
            self._load_saved()  # a newer saved session wins over memory
            session = self._session
            if not session:
                raise _expired()
            if used is not None and session.get("access_token") != used:
                return
            refresh = session.get("refresh_token")
            if not refresh:
                raise _expired()
            data = await self._token_call(
                {
                    "refresh_token": refresh,
                    "grant_type": "refresh_token",
                    "client_id": CLIENT_ID,
                }
            )
            self._keep(data)
            save_session(self.name, self._email, self.session() or {}, env=False)

    async def _club(
        self, path: str, body: dict[str, Any] | None = None, params: dict[str, Any] | None = None
    ) -> Any:
        """One call to the customer-program backend, refreshing once on a 401.
        A body means POST, no body means GET (receipts)."""
        await self._ensure()
        for fresh in (False, True):
            used = (self._session or {}).get("access_token")
            resp = await request(
                self._client,
                "POST" if body is not None else "GET",
                f"{CLUB}/{path}",
                NAME,
                json=body,
                params=params,
                headers=self._headers(),
            )
            if resp.status_code == 401 and not fresh:
                await self._refresh(used)
                continue
            if resp.status_code != 200:
                raise StoreError(f"Netto afviste kaldet ({resp.status_code}). Prøv igen senere.")
            try:
                return resp.json()
            except ValueError:
                return {}
        raise _expired()

    async def list_id(self) -> str:
        session = await self._ensure()
        shared = session.get("shared_list_id")
        if not shared:  # an older saved login without a list: make one, then save it
            await self._share()
            save_session(self.name, self._email, self.session() or {}, env=False)
            shared = (self._session or {})["shared_list_id"]
        return shared
