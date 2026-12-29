"""Command line for a human in a terminal: save or remove a store login.

    handle-mcp login                    on a terminal: pick your stores, then as below for each
    handle-mcp login nemlig             asks for email and password, logs in, saves the store's
                                        session in the keychain
    handle-mcp login nemlig --from-env  reads HANDLE_NEMLIG_EMAIL/_PASSWORD, logs in, saves the
                                        session in ~/.config/handle-mcp/nemlig.json (chmod 600).
                                        For a headless machine or an AI agent with no terminal.
    handle-mcp login rema1000 --app     logs in on REMA's own page in a browser window (the
                                        app's OAuth flow with PKCE); handle-mcp never sees the
                                        password. Needs the optional app-login extra.
    handle-mcp logout nemlig            removes the login from the keychain and the file
    handle-mcp telemetry on|off|status  anonymous usage counts: off until you say yes (ADR 0014)

A store that needs a pickup store (REMA 1000) asks for it after the login, on this terminal.
With --from-env, set HANDLE_<STORE>_STORE_ID (store ids, comma-separated) for the server.

The password is used for one login and then forgotten: never saved, echoed or logged. Only the
session the store gives back is saved (docs/adr/0003). When it expires, log in again.
"""

from __future__ import annotations

import getpass
import logging
import os
import sys
from typing import Any

from keyring.errors import KeyringError

from handle_mcp import login_check, question, telemetry, tui
from handle_mcp import stores as registry
from handle_mcp.login_check import _ask, _choose  # noqa: F401  (the store choice, for tests)


def configure_logging() -> None:
    """Log to stderr. httpx logs every request URL at INFO, and URLs can hold ids and
    tokens. MCP clients keep stderr in log files, so httpx only speaks on warnings."""
    logging.basicConfig(stream=sys.stderr, level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def main(mcp: Any) -> None:
    """`handle-mcp`: the MCP server over stdio, or with arguments this command line."""
    configure_logging()
    args = sys.argv[1:]
    if "--no-telemetry" in args:
        telemetry.disable()
        args.remove("--no-telemetry")
    if args:  # `handle-mcp login <store>` from a terminal, not from an MCP client
        sys.exit(run(args))
    telemetry.start()
    mcp.run("stdio")


def _say(text: str) -> None:
    sys.stderr.write(text + "\n")


def run(args: list[str]) -> int:
    known = ", ".join(sorted(registry.STORES))
    if args[:1] == ["telemetry"]:
        return _telemetry(args[1:])
    from_env = "--from-env" in args
    app = "--app" in args
    args = [a for a in args if a not in ("--from-env", "--app")]
    if args == ["login"] and not from_env and not app and tui.fancy():
        return _login_picked()
    if (
        len(args) != 2
        or args[0] not in ("login", "logout")
        or args[1] not in registry.STORES
        or (app and (args != ["login", "rema1000"] or from_env))
    ):
        _say(
            "Brug: handle-mcp login <butik> [--from-env]  eller  handle-mcp logout <butik>\n"
            "REMA 1000 i browseren: handle-mcp login rema1000 --app\n"
            f"Butikker: {known}\n"
            "Uden terminal: sæt HANDLE_<BUTIK>_EMAIL og HANDLE_<BUTIK>_PASSWORD, kør med --from-env\n"
            "Anonym tælling: handle-mcp telemetry on|off|status"
        )
        return 2
    command, store = args
    if command == "logout":
        return _logout(store)
    if from_env:
        return _login_from_env(store)
    fancy = tui.fancy()  # a real terminal gets the logo, frames and arrow keys; the words stay
    if fancy:
        tui.banner(store)
    code = _login(store, fancy, app=app)
    if code == 0:
        _ask_telemetry(fancy)
    return min(code, 1)


def _login_picked() -> int:
    """`handle-mcp login` with no store, on a terminal that can show a list: pick the stores,
    log in to each in turn. The question about counting comes once, after a login that worked."""
    tui.banner()
    labels = {registry.LABELS.get(store, store): store for store in registry.STORES}
    hint = "Pil op/ned flytter. Enter vælger og fravælger."
    picked = [labels[p] for p in tui.choose("Hvor handler du?", list(labels), hint, many=True)]
    if not picked:
        _say("Ingen butik valgt. Intet er gemt.")
        return 1
    codes: list[int] = []
    for store in picked:
        codes.append(_login(store, fancy=True))
        if codes[-1] == LEFT:  # Ctrl-C or nothing typed: the human is done, ask for no more
            break
    if 0 in codes:
        _ask_telemetry(fancy=True)
    return min(max(codes), 1)


LEFT = 2  # _login: no email or no password was given


def _login(store: str, fancy: bool, app: bool = False) -> int:
    if fancy:
        hint = (
            "Kun som navn på det gemte login. Kodeordet skriver du på REMA 1000s egen side."
            if app
            else "Den email, du bruger på butikkens hjemmeside."
        )
        email = tui.text(f"Email til {store}", hint)
        # No email (empty, or Ctrl-C): stop here, do not ask for the password.
        # App login never asks for a password here: it is typed on REMA's page.
        password = (
            ""
            if app
            else email and tui.password(f"Kodeord til {store}", "Vises ikke, og gemmes ikke.")
        )
    else:
        if app:
            _say(
                "Log ind på REMA 1000 i browseren. Emailen er kun navn på det gemte login; "
                "kodeordet skriver du på REMA 1000s egen side, aldrig her."
            )
        else:
            _say(
                f"Log ind på {store}. Brug den email og det kodeord, "
                "du bruger på butikkens hjemmeside."
            )
        sys.stderr.write(f"Email til {store}: ")
        sys.stderr.flush()
        email = sys.stdin.readline().strip()
        password = "" if app else getpass.getpass(f"Kodeord til {store} (vises ikke): ")
    if not email or (not app and not password):
        _say(
            "Email skal udfyldes. Intet er gemt."
            if app
            else "Email og kodeord skal udfyldes. Intet er gemt."
        )
        return LEFT
    working = "Åbner REMA 1000-login i browseren…" if app else f"Logger ind hos {store}…"
    (tui.working if fancy else _say)(working)  # the store can be slow
    try:  # log in first, save after: a failed login never touches a saved one
        session = (
            login_check.check_app(store)
            if app
            else login_check.check(store, email, password, choose=True)
        )
    except registry.StoreError as exc:
        text = f"Login blev ikke gemt: {exc}\nEt tidligere gemt login er uændret."
        tui.failed(text) if fancy else _say(text)
        return 1
    try:
        registry.keychain_set(store, email, session)
    except Exception as exc:  # noqa: BLE001  the Windows backend raises its own type
        if app:  # no password to retype via --from-env, so the config file is the fallback
            try:
                path = registry.config_set(store, email, session)
            except OSError as file_exc:
                _say(f"Kunne ikke gemme sessionen ({type(file_exc).__name__}). Intet er gemt.")
                return 1
            _say(
                f"Logget ind på {store}. Nøgleringen virkede ikke "
                f"({type(exc).__name__}), så sessionen er gemt i {path} "
                "(kun du kan læse den). Kodeordet er ikke gemt."
            )
            return 0
        _say(
            f"Kunne ikke gemme i nøgleringen ({type(exc).__name__}). Intet er gemt.\n"
            f"Uden nøglering: sæt HANDLE_{store.upper()}_EMAIL og _PASSWORD, "
            f"og kør: handle-mcp login {store} --from-env"
        )
        return 1
    text = f"Logget ind på {store}. Sessionen er gemt i nøgleringen. Kodeordet er ikke gemt."
    tui.done(text) if fancy else _say(text)
    return 0


def _ask_telemetry(fancy: bool = False) -> None:
    """Once, on a real terminal, after a login that worked. Enter or anything but yes is a no."""
    try:
        if not telemetry.ask() or not sys.stdin.isatty():
            return
        if fancy:
            names = tuple(name for name, _ in question.FACTS)
            tui.frame(question.TITLE, question.body(), dim=names)
            hint = "Pil op/ned vælger. Enter bekræfter."
            yes = tui.choose("Tæl med?", ["Nej", "Ja"], hint) == "Ja"
        else:
            _say(question.question(color=tui.color()))
            yes = _ask("  Tæl med? (j = ja, Enter = nej): ").lower() in ("j", "ja", "y", "yes")
        telemetry.set_consent(yes)
        text = "Tak. Tællingen er slået til." if yes else "Tællingen er slået fra. Intet sendes."
        tui.done(text) if fancy else _say(text)
    except Exception:  # the question never breaks a login
        logging.getLogger(__name__).debug("telemetry question failed", exc_info=True)


FORCED_OFF = "HANDLE_TELEMETRY=0, DO_NOT_TRACK=1 eller --no-telemetry er sat, og de vinder."


def _telemetry(args: list[str]) -> int:
    if args not in (["on"], ["off"], ["status"]):
        _say("Brug: handle-mcp telemetry on|off|status")
        return 2
    try:
        if args != ["status"]:
            telemetry.set_consent(args == ["on"])
    except OSError as exc:
        _say(f"Kunne ikke gemme dit svar ({type(exc).__name__}). Intet er ændret.")
        return 1
    if args == ["on"]:
        _say("Det har du sagt ja til:\n" + question.QUESTION)
    if args == ["off"]:
        _say("Tællingen er slået fra. Intet sendes.")
    elif telemetry.enabled():
        _say("Anonym tælling er slået til. Fra igen: handle-mcp telemetry off")
    elif telemetry.forced_off():
        _say(f"Anonym tælling er slået fra: {FORCED_OFF}")
    else:
        asked = "" if telemetry.answer() is not None else " Du er ikke blevet spurgt endnu."
        _say(f"Anonym tælling er slået fra.{asked}")
    return 0


def _logout(store: str) -> int:
    removed = ["config-filen"] if registry.config_delete(store) else []
    try:
        if registry.keychain_delete(store):
            removed.append("nøgleringen")
    except KeyringError as exc:
        if not removed:
            _say(f"Ingen nøglering på denne maskine: {exc}")
            return 1
    except Exception as exc:  # noqa: BLE001  the Windows backend raises its own type
        _say(f"Kunne ikke slette fra nøgleringen ({type(exc).__name__}).")
        return 1
    _say(f"Login slettet fra {' og '.join(removed)}." if removed else "Der var intet gemt login.")
    return 0


def _login_from_env(store: str) -> int:
    """No terminal, no keychain: a headless box or an AI agent. The env vars are read once,
    checked against the store and saved in a file only the owner can read."""
    prefix = f"HANDLE_{store.upper()}_"
    email, password = os.environ.get(prefix + "EMAIL"), os.environ.get(prefix + "PASSWORD")
    if not email or not password:
        _say(f"Sæt {prefix}EMAIL og {prefix}PASSWORD, og kør igen. Intet er gemt.")
        return 1
    try:  # log in first, save after: a failed login never touches a saved one
        session = login_check.check(store, email, password)
    except registry.StoreError as exc:
        _say(f"Login blev ikke gemt: {exc}\nEt tidligere gemt login er uændret.")
        return 1
    path = registry.config_set(store, email, session)
    _say(
        f"Logget ind på {store}. Sessionen er gemt i {path} (kun du kan læse den). "
        f"Kodeordet er ikke gemt: fjern {prefix}PASSWORD igen."
    )
    try:
        shadowed = registry.keychain_get(store) is not None
    except registry.StoreError:  # a broken entry: load_login will complain about it too
        shadowed = True
    if shadowed:  # load_login reads the keychain first
        _say(
            f"OBS: nøgleringen har også et login til {store}, og det vinder over filen. "
            f"Fjern det med: handle-mcp logout {store}, og kør så --from-env igen."
        )
    return 0
