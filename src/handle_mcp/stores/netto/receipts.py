"""Netto receipts: the digital receipts in Netto+ (docs/adr/0027).

`orders` is the receipt list (GET api/cp/receipt, grouped by month in the app),
`order` one receipt with its lines (GET api/cp/receipt/details?receiptId=).
Read only: refunds and hiding notifications are never touched. Money is kroner
here, not øre: the total is read from the app's own text ("123,45 kr.") so the
øre survive, and line prices are kroner as numbers.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from handle_mcp.models import CartLine, Order
from handle_mcp.stores import StoreError

TZ = ZoneInfo("Europe/Copenhagen")


def _money(value: Any, text: Any = None) -> Decimal:
    """Kroner from the app's text when it has one, else the number beside it."""
    match = re.search(r"(-?[\d.]+),(\d{2})", str(text or ""))
    if match:
        return Decimal(match.group(1).replace(".", "") + "." + match.group(2))
    if isinstance(value, bool) or value is None:
        return Decimal(0)
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except InvalidOperation:
        return Decimal(0)


def _when(posting_date: Any) -> datetime | None:
    """Epoch seconds (10 digits live) or milliseconds, in Danish time."""
    if not isinstance(posting_date, (int, float)) or posting_date <= 0:
        return None
    seconds = posting_date / 1000 if posting_date > 10**11 else posting_date
    return datetime.fromtimestamp(seconds, UTC).astimezone(TZ)


def _order(receipt: dict, lines: list[CartLine] | None = None) -> Order:
    store = str(receipt.get("storeName") or "Netto")
    return Order(
        store="netto",
        id=str(receipt.get("id") or ""),
        status=store,
        total=_money(receipt.get("salesTotal"), receipt.get("salesTotalTxt")),
        placed_at=_when(receipt.get("postingDate")),
        lines=lines or [],
    )


class NettoReceiptsMixin:
    """orders and order from the receipts. Needs `_club()` from auth.py."""

    name: str

    async def orders(self, limit: int = 10) -> list[Order]:
        data = await self._club("api/cp/receipt")  # type: ignore[attr-defined]
        groups = data.get("receiptsList") if isinstance(data, dict) else None
        if not isinstance(groups, list):
            raise StoreError("Netto-kvitteringer har ændret format. handle-mcp skal opdateres.")
        receipts = [
            r
            for group in groups
            if isinstance(group, dict)
            for r in group.get("receipts") or []
            if isinstance(r, dict) and r.get("id")
        ]
        receipts.sort(key=lambda r: r.get("postingDate") or 0, reverse=True)
        return [_order(r) for r in receipts[:limit]]

    async def order(self, order_id: str) -> Order:
        data = await self._club(  # type: ignore[attr-defined]
            "api/cp/receipt/details", params={"receiptId": order_id}
        )
        detail = data[0] if isinstance(data, list) and data else None
        if not isinstance(detail, dict):
            raise StoreError(f"Fandt ikke kvitteringen {order_id} hos Netto.")
        items = [i for i in detail.get("lineItems") or [] if isinstance(i, dict)]
        # A receipt line carries an EAN; set_cart_quantities needs the Algolia
        # id, so look the barcodes up in one search (unfound keep their EAN,
        # which set_quantities resolves the same way).
        eans = [str(i["ean"]) for i in items if i.get("ean")]
        by_ean: dict[str, str] = {}
        if eans:
            try:
                by_ean = {
                    p.ean: p.id
                    for p in await self._by_eans(eans)
                    if p.ean  # type: ignore[attr-defined]
                }
            except StoreError:
                by_ean = {}
        lines = []
        for item in items:
            qty = item.get("qtyInSalesUnit")
            ean = str(item.get("ean") or "")
            lines.append(
                CartLine(
                    product_id=by_ean.get(ean) or ean or str(item.get("articleNumber") or ""),
                    name=str(item.get("articleDescription") or ""),
                    # Weighed goods carry a fractional qty (0,5 kg): that is one
                    # pack to buy again, never 0.
                    quantity=max(1, int(qty + 0.5))
                    if isinstance(qty, (int, float)) and qty > 0
                    else 1,
                    line_total=_money(item.get("salesPrice")),
                )
            )
        total = sum((line.line_total for line in lines), Decimal(0))
        # The detail header carries no total; the lines add up to the receipt's.
        receipt = dict(detail)
        receipt.setdefault("salesTotal", total)
        return _order(receipt, lines)
