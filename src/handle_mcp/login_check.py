"""Checking a login for `handle-mcp login`: a real login, then the store choice.

Split out of cli.py, which prompts and saves; this module only verifies. Nothing is
saved here, and a failed check never touches a saved login.
"""

from __future__ import annotations

import asyncio
import os
import sys
from typing import Any

from handle_mcp import stores as registry


def _say(text: str) -> None:
    sys.stderr.write(text + "\n")


def _ask(text: str) -> str:
    sys.stderr.write(text)
    sys.stderr.flush()
    return sys.stdin.readline().strip()


def _numbers(raw: str, most: int) -> list[int]:
    """ "2, 1" as list positions 1..most, in order, without repeats."""
    out: list[int] = []
    for part in raw.replace(" ", ",").split(","):
        if part.isdigit() and 1 <= int(part) <= most and int(part) not in out:
            out.append(int(part))
    return out


async def _choose(instance: Any) -> None:
    """Pick the stores in order of preference. The list is the store's own, shown here only."""
    _say("Vælg de butikker, du vil bruge, i den rækkefølge du foretrækker dem.")
    while query := _ask("Søg efter butik (postnummer, by eller navn; tom = spring over): "):
        choices = await instance.store_choices(query)
        if not choices:
            _say("Ingen butikker passer. Prøv en anden søgning.")
            continue
        for i, (_, text) in enumerate(choices, 1):
            _say(f"{i:>3}. {text}")
        picked = _numbers(_ask("Skriv numrene, fx 2,1 (tom = søg igen): "), len(choices))
        if picked:
            instance.choose_stores([choices[i - 1][0] for i in picked])
            _say("Valgt: " + " | ".join(choices[i - 1][1] for i in picked))
            return
    _say(f"Ingen butik valgt. Vælg senere med: handle-mcp login {instance.name}")


async def _verify(instance: Any, choose: bool) -> None:
    check = getattr(instance, "check_login", None)  # a store with no cart to read yet
    await (check() if check else instance.get_cart())
    if choose and hasattr(instance, "store_choices"):
        await _choose(instance)


def _session(store: str, instance: Any) -> dict[str, str]:
    session = instance.session()
    if not session:
        raise registry.StoreError(f"{store} gav ingen session tilbage. API'et kan have ændret sig.")
    return session


def check(store: str, email: str, password: str, choose: bool = False) -> dict[str, str]:
    """A real, read-only login with these values (they win over saved ones via env vars).
    With `choose`, a store that needs a pickup store asks for it. Returns the session."""
    prefix = f"HANDLE_{store.upper()}_"
    keys = {prefix + "EMAIL": email, prefix + "PASSWORD": password}
    before = {k: os.environ.get(k) for k in keys}
    os.environ.update(keys)
    instance = registry.STORES[store]()
    try:
        asyncio.run(_verify(instance, choose))
    finally:
        for k, v in before.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return _session(store, instance)


def check_app(store: str) -> dict[str, str]:
    """A real app login in a browser window (REMA 1000 only, see --app), then the store
    choice. The password is typed on REMA's page and never reaches this process."""
    instance = registry.STORES[store]()

    async def verify() -> None:
        await instance.login_app()  # type: ignore[attr-defined]
        if hasattr(instance, "store_choices"):
            await _choose(instance)

    asyncio.run(verify())
    return _session(store, instance)
