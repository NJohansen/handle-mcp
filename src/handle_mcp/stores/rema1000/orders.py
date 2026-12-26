"""REMA 1000's past orders: the Køb & Hent orders on shop.rema1000.dk/konto/ordrer.

Read only, with the calls that page makes. The page also asks for the order's payment: this
never does. What was bought at the till in a store is not in the list. `total_price` is the order
as placed: a product that was sold out is still in it. See docs/research.md.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from handle_mcp.models import CartLine, Order
from handle_mcp.stores import StoreError
from handle_mcp.stores.rema1000.pickup import TZ
from handle_mcp.stores.rema1000.shopping_list import _num, _qty

PER_PAGE = 50
MAX_PAGES = 20
STATUS = {  # REMA's codes → Danish words. An unknown code is shown as it is.
    "pending_payment": "Afventer betaling",
    "confirmed": "Bestilt",
    "processing": "Under behandling",
    "ready_for_pickup": "Klar til afhentning",
    "completed": "Afhentet",
    "cancelled": "Annulleret",
}


def _when(value: Any) -> datetime | None:
    try:
        at = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return at.astimezone(TZ) if at.tzinfo else at.replace(tzinfo=TZ)


def _line(item: dict) -> CartLine | None:
    """What was bought: the replacement when REMA swapped the product. None for a sold-out
    product and for a line that is no product (a fee)."""
    product = item.get("product")
    if item.get("type") != "product" or not isinstance(product, dict):
        return None
    price = item.get("total_price")
    if isinstance(product.get("replacement"), dict):
        product, price = product["replacement"], item.get("replacement_total_price")
    elif item.get("sold_out"):
        return None
    total = _num(price)
    if total is None or product.get("id") is None:  # never a line at 0 kr by guess
        raise StoreError("REMA 1000 har ændret sit svar om ordrer. handle-mcp skal opdateres.")
    return CartLine(str(product["id"]), str(product.get("name") or ""), _qty(item), total)


class RemaOrdersMixin:
    """orders and order. Needs `_api()`, `_api_json()`, `_bearer()`, `_user` from
    RemaAuthMixin."""

    name: str
    _user: int | None

    async def _orders_path(self) -> str:
        await self._bearer()
        if not self._user:
            raise StoreError("REMA 1000: login gav intet bruger-id. API'et kan have ændret sig.")
        return f"v3/users/{self._user}/orders"

    async def _rows(
        self, path: str, what: str, params: dict | None = None, most: int | None = None
    ) -> list[dict]:
        """The rows of a paged list, all of them or the first `most`."""
        rows: list[dict] = []
        for page in range(1, MAX_PAGES + 1):
            data = await self._api_json(
                path, what, (params or {}) | {"per_page": PER_PAGE, "page": page}
            )
            if not isinstance(data.get("data"), list):
                raise StoreError(f"REMA 1000 har ændret sit svar ({what}). Opdatér handle-mcp.")
            rows += [r for r in data["data"] if isinstance(r, dict)]
            last = _num(((data.get("meta") or {}).get("pagination") or {}).get("last_page")) or 1
            if page >= last or (most is not None and len(rows) >= most):
                break
        return rows[:most]

    def _order(self, o: dict, lines: list[CartLine] | None = None) -> Order:
        pickup = (o.get("fulfillment") or {}).get("pickup") or {}
        code = str(o.get("status") or "")
        return Order(
            store=self.name,
            id=str(o.get("id", "")),
            status=STATUS.get(code, code or "ukendt"),
            total=_num(o.get("total_price")),
            placed_at=_when(o.get("placed_at")),
            delivery_start=_when(pickup.get("from_time")),
            delivery_end=_when(pickup.get("to_time")),
            lines=lines or [],
        )

    async def orders(self, limit: int = 10) -> list[Order]:
        """REMA lists open and finished orders apart, so both are read. Newest first."""
        path = await self._orders_path()
        found: list[Order] = []
        for done in ("false", "true"):
            rows = await self._rows(path, "dine ordrer", {"filter[completed]": done}, limit)
            found += [self._order(r) for r in rows]
        first = datetime.min.replace(tzinfo=UTC)
        return sorted(found, key=lambda o: o.placed_at or first, reverse=True)[:limit]

    async def order(self, order_id: str) -> Order:
        if not re.fullmatch(r"[1-9][0-9]{0,19}", order_id):  # it goes into the URL path
            raise StoreError("Ordrenummeret skal være tal, som i get_orders.")
        path = f"{await self._orders_path()}/{order_id}"
        resp = await self._api("GET", path)
        if resp.status_code == 404:
            raise StoreError(f"Fandt ikke ordre {order_id} hos REMA 1000.")
        try:
            found = resp.json().get("data") if resp.status_code == 200 else None
        except (ValueError, AttributeError):
            found = None
        if not isinstance(found, dict):
            raise StoreError(f"REMA 1000 kunne ikke vise ordre {order_id} ({resp.status_code}).")
        items = await self._rows(f"{path}/items", "ordrens varer")
        return self._order(found, [line for i in items if (line := _line(i))])
