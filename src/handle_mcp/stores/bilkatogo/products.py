"""BilkaToGo products: one Algolia hit as a Product.

The search (__init__.py) asks Algolia for SEARCH_FIELDS and the store's own `storeData.<sid>`.
Prices are in øre. Shapes: tests/fixtures/bilkatogo/README.md.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from handle_mcp.models import Product, picture
from handle_mcp.stores import StoreError

UNITS = {"kg": "kg", "ltr": "l", "l": "l", "stk": "stk"}
GENERIC_OFFERS = {"Se Her"}  # offerDescription with no real text (docs/research.md)
SEARCH_FIELDS = [
    "name",
    "brand",
    "gtin",
    "netcontent",
    "productType",
    "deepestCategoryPath",
    "price",  # the price without the offer
    "isInCurrentLeaflet",
    "leafletTitle",  # the leaflet's name for the offer
    "attributes",  # the marks: "Økomærket DK", "Laktosefri"
    "images",  # links to the product's pictures, the first is the pack
    "countryOfOrigin",  # ["Spanien"], or several for a mix; empty on most packed goods
]


def _kr(ore: Any) -> Decimal:
    try:
        return Decimal(str(ore or 0)).scaleb(-2)
    except (InvalidOperation, ValueError) as exc:
        raise StoreError(f"BilkaToGo sendte et ukendt beløb: {ore!r}.") from exc


def _campaign(offer: str | None) -> str | None:
    """'Skarp pris' stays, 'Mix 10 for 25,00' is 'Mix', leaflet offers are 'Tilbud'."""
    if not offer:
        return None
    return offer if offer == "Skarp pris" else "Mix" if offer.startswith("Mix ") else "Tilbud"


def product(hit: dict, sid: str) -> Product | None:
    """One product from an Algolia hit, with the prices of store `sid`. None when that store
    does not sell it."""
    store = (hit.get("storeData") or {}).get(sid)
    if not store:
        return None
    attrs = [a for a in hit.get("attributes") or [] if isinstance(a, dict)]  # the marks
    unit = (store.get("unitsOfMeasurePriceUnit") or "").rstrip(".").lower()
    now, normal = _kr(store.get("price")), _kr(hit.get("price"))
    before = normal if normal > now else None
    offer = store.get("offerDescription") or None
    if offer in GENERIC_OFFERS:  # a leaflet offer with no text of its own
        offer = f"Tilbud, før {before:.2f} kr".replace(".", ",") if before else "Tilbud"
    leaflet = str(hit.get("leafletTitle") or "").strip() if offer else ""
    text = f"{offer} (avisen: {leaflet})" if hit.get("isInCurrentLeaflet") and leaflet else offer
    shown = store.get("unitsOfMeasureShowPrice")  # with the offer; unitsOfMeasurePrice is without
    return Product(
        store="bilkatogo",
        id=str(hit["objectID"]),
        name=hit.get("name", ""),
        price=now,  # what you pay now, offer included
        brand=hit.get("brand") or None,
        size=hit.get("netcontent") or None,
        unit_price=_kr(shown or store.get("unitsOfMeasurePrice")) if unit else None,
        unit=UNITS.get(unit, unit or None),
        ean=hit.get("gtin") or None,
        image=next(map(picture, hit.get("images") or []), None),
        on_offer=bool(offer),
        offer_text=text,
        before_price=before if offer else None,
        campaign=_campaign(offer),
        max_per_order=(int(store.get("offerMax") or 0) or None) if offer else None,
        available=bool(store.get("inStock")),
        category=" > ".join(
            x for x in (hit.get("deepestCategoryPath"), hit.get("productType")) if x
        )
        or None,
        labels=[str(a["attributeName"]) for a in attrs if a.get("attributeName")],
        origin=[str(c) for c in hit.get("countryOfOrigin") or [] if c] or None,
    )
