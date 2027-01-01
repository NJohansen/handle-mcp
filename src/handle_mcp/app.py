"""The MCP server object and what every tool module shares: limits, annotations, store
selection, error handling and `_out()`, through which every answer passes privacy.scrub().

read_tools.py and cart_tools.py register their tools on `mcp` here. server.py is only the
entry point: no module imports it.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from handle_mcp import links, telemetry
from handle_mcp import stores as registry
from handle_mcp.privacy import jsonable, scrub, scrub_text

log = logging.getLogger("handle_mcp")

MAX_ITEMS = 50  # per set_cart_quantities or compare_basket call
MAX_QUANTITY = 50  # per product
MAX_RESULTS = 25
MAX_RECIPES = 100  # per list_recipes call, per store: names and links, a small answer
# list_offers with a category, per store: 100 products are more than a client reads in one answer
CATEGORY_RESULTS = MAX_CATEGORY_RESULTS = 60
MAX_OFFSET = 900  # how far into a category a page can start; REMA 1000 reads all before it
MAX_DAYS = 14
MIN_PERSONS, MAX_PERSONS = 2, 12  # nemlig: 2-12

# Arguments many tools share. The description is what the model reads about the argument.
StoreName = Annotated[
    str, Field(description='One store: "nemlig", "bilkatogo", "rema1000" or "netto".')
]
StoreNames = Annotated[
    list[str] | None,
    Field(description='Stores to ask, e.g. ["nemlig", "rema1000"]. Leave out to ask every store.'),
]


READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True)
WRITE = ToolAnnotations(
    readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=True
)
ADD = ToolAnnotations(  # add_recipe_to_cart: twice adds twice
    readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True
)

mcp = MCPServer(
    "handle",
    instructions=(
        "Tools for Danish grocery stores. You can search, compare "
        "baskets, find recipes, list delivery times and change cart quantities. Netto has no "
        "delivery: its cart is the Netto+ shopping list. You can never order or pay: the human "
        "always does that in the store or on the store's website. "
        "If the human is new or unsure what to ask, suggest, in their language: 'Vi har "
        "4.000 kr. til mad om måneden. Lav ugens madplan.' Before a meal plan, if you do not "
        "know it yet, ask at most 3 short questions: how many eat (adults, children), what "
        "they love and never eat, and which store (or the cheapest). A monthly budget becomes "
        "a weekly one: what is left of it divided by the weeks left in the month, this week "
        "included, at least 1. Show that sum."
    ),
)

_instances: dict[str, registry.Store] = {}


def _store(name: str) -> registry.Store:
    if name not in registry.STORES:
        known = ", ".join(sorted(registry.STORES)) or "ingen endnu"
        raise ToolError(f"Ukendt butik '{name}'. Kendte butikker: {known}.")
    if name not in _instances:
        _instances[name] = registry.STORES[name]()
    return _instances[name]


def _default() -> list[str]:
    """The stores for a call that names none: HANDLE_STORES ("bilkatogo,rema1000"), else all.
    For a household a store does not deliver to (#210)."""
    chosen = [n.strip().lower() for n in os.environ.get("HANDLE_STORES", "").split(",")]
    chosen = list(dict.fromkeys(n for n in chosen if n))
    known = ", ".join(sorted(registry.STORES))
    for name in chosen:
        if name not in registry.STORES:
            raise ToolError(
                f"HANDLE_STORES har en ukendt butik '{name}'. Kendte butikker: {known}."
            )
    return chosen or sorted(registry.STORES)


def _names(requested: list[str] | None) -> list[str]:
    names = requested or _default()
    if not names:
        raise ToolError("Ingen butikker er sat op endnu.")
    for name in names:
        _store(name)  # fail early on an unknown name
    return names


def _persons(persons: int | None) -> int | None:
    return None if persons is None else max(MIN_PERSONS, min(persons, MAX_PERSONS))


def _tool(annotations: ToolAnnotations) -> Callable[[Callable], Callable]:
    """`mcp.tool`, and count the day's first tool call (telemetry.counted)."""

    def register(fn: Callable) -> Callable:
        counted = telemetry.counted(fn)
        # Text only: the wrapper answers a str, so no output schema may promise a dict.
        mcp.tool(annotations=annotations, structured_output=False)(_one_line(counted))
        return counted  # Python callers (the tests) still get the dict

    return register


def _one_line(fn: Callable) -> Callable:
    """The answer as JSON on one line. The MCP library indents a dict by two spaces: on a
    long basket a fifth of the answer was spaces, and clients refuse an answer that is too long."""

    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> str:
        answer = await fn(*args, **kwargs)
        return json.dumps(answer, ensure_ascii=False, separators=(",", ":"))

    return wrapper


def _out(value: Any) -> dict[str, Any]:
    result = scrub(jsonable(value))
    return result if isinstance(result, dict) else {"result": result}


def _error_text(store: str, exc: BaseException) -> str:
    """The error the model sees. A store's own message may echo personal data: scrub it."""
    return scrub_text(_error_reason(store, exc))


def _error_reason(store: str, exc: BaseException) -> str:
    if isinstance(exc, NotImplementedError):
        return f"{store} kan ikke det endnu."
    if isinstance(exc, registry.StoreError):
        return f"{store}: {exc}"
    log.exception("%s failed", store, exc_info=exc)
    return f"{store}: uventet fejl ({type(exc).__name__}). Se serverens log."


async def _call(store: str, method: str, *args: Any) -> Any:
    try:
        if method == "cart":  # the cart with its tagged link (links.py)
            return await links.cart(_store(store), *args)
        return await getattr(_store(store), method)(*args)
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(_error_text(store, exc)) from exc


async def _each(names: list[str], work: Callable[[Any], Awaitable[Any]]) -> dict[str, Any]:
    """Run `work(store)` for every store at once. One store failing never stops the others."""
    results = await asyncio.gather(*(work(_store(n)) for n in names), return_exceptions=True)
    return {
        name: {"error": _error_text(name, r)} if isinstance(r, BaseException) else r
        for name, r in zip(names, results, strict=True)
    }
