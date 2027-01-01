"""Netto: search and offers from the Netto+ app's Algolia index, the cart is the
shared Netto+ shopping list (auth.py, shopping_list.py, docs/adr/0027).

Netto has no home delivery and no webshop cart: the human shops in the store
and pays there. Prices are the app's default store (7701, as the app itself
shows before a store is chosen) and can differ in the human's own Netto.
Money comes in øre. Search needs no login; the list does.
"""

from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

import httpx

from handle_mcp.models import (
    DeliveryInfo,
    DeliverySlot,
    Product,
    ProductNutrition,
    Recipe,
    RecipeDetails,
    StoreTerms,
    picture,
)
from handle_mcp.stores import StoreError
from handle_mcp.stores._http import request
from handle_mcp.stores.bilkatogo.algolia import OFFER_CATEGORIES
from handle_mcp.stores.netto.auth import NettoAuthMixin
from handle_mcp.stores.netto.receipts import NettoReceiptsMixin
from handle_mcp.stores.netto.shopping_list import NettoListMixin

ALGOLIA = "https://f9vbjlr1bk-dsn.algolia.net/1/indexes/*/queries"
# Public search-only key from the Netto+ app itself, as BilkaToGo's is from its
# website. Not a secret: every app install sends it.
ALGOLIA_HEADERS = {
    "x-algolia-application-id": "F9VBJLR1BK",
    "x-algolia-api-key": "d4f161f51f749bdd5baf699175d5f956",
}
INDEX = "prod_NETTO_PRODUCTS"
STORE_ID = "7701"  # the app's default shopping-list store; its prices are shown
FIELDS = [
    "name",
    "description",
    "units",
    "unitsOfMeasure",
    "categories",
    "objectID",
    "images",
    "cpOffer",
    "cpOfferPrice",
    "manufacturer",
    "brand",
    "gtin",
    "properties",
    "isInOffer",
    "isInCurrentLeaflet",
    f"storeData.{STORE_ID}",
]
NOTE = (
    "Netto har ingen hjemlevering: kurven er indkøbslisten i Netto+ appen, og du "
    "handler og betaler selv i butikken. Priserne er appens standardbutik."
)


def _kr(ore: Any) -> Decimal | None:
    if isinstance(ore, bool) or not isinstance(ore, (int, float)) or ore <= 0:
        return None
    return (Decimal(str(ore)) / 100).quantize(Decimal("0.01"))


def _size(hit: dict) -> str | None:
    units, measure = hit.get("units"), str(hit.get("unitsOfMeasure") or "").strip()
    if not measure:
        return None
    if isinstance(units, (int, float)) and units > 0:
        amount = f"{units:g}".replace(".", ",")
        return f"{amount} {measure}"
    return measure


def product(hit: dict) -> Product | None:
    """One product from the Netto index. None when it has no price."""
    data = (hit.get("storeData") or {}).get(STORE_ID) or {}
    price = _kr(data.get("price"))
    if price is None or not hit.get("objectID"):
        return None
    offer_price = _kr(hit.get("cpOfferPrice")) if hit.get("cpOffer") else None
    before = None
    if offer_price is not None and offer_price < price:
        before, price = price, offer_price
    offer_text = str(data.get("offerDescription") or "").strip() or None
    on_offer = bool(
        before is not None
        or offer_text
        or STORE_ID in [str(s) for s in hit.get("isInOffer") or []]
        or hit.get("isInCurrentLeaflet")
    )
    categories = hit.get("categories") or {}
    deepest = next(
        (categories[k][0] for k in ("lvl3", "lvl2", "lvl1", "lvl0") if categories.get(k)),
        None,
    )
    images = hit.get("images") if isinstance(hit.get("images"), list) else []
    return Product(
        store="netto",
        id=str(hit["objectID"]),
        name=str(hit.get("name") or ""),
        price=price,
        brand=str(hit.get("brand") or hit.get("manufacturer") or "").strip() or None,
        size=_size(hit),
        # The unit price is for the shelf price; a Netto+ offer price has none here.
        unit_price=None if before is not None else _kr(data.get("unitsOfMeasureShowPrice")),
        unit=str(data.get("unitsOfMeasurePriceUnit") or "").strip() or None,
        ean=str(hit["gtin"]) if hit.get("gtin") else None,
        on_offer=on_offer,
        offer_text=offer_text or ("Netto+ tilbud" if before is not None else None),
        before_price=before,
        available=data.get("inStock") is not False,
        category=deepest,
        campaign="Netto-avis" if hit.get("isInCurrentLeaflet") else None,
        labels=[str(p) for p in hit.get("properties") or [] if isinstance(p, str)],
        image=next((picture(i) for i in images), None),
    )


class NettoStore(NettoAuthMixin, NettoListMixin, NettoReceiptsMixin):
    name = "netto"
    cart_page = "https://netto.dk/netto-plus/"  # the list lives in the Netto+ app

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client or httpx.AsyncClient(timeout=20)
        self._session: dict[str, str] | None = None
        self._email = ""
        self._auth_lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()

    async def _algolia(
        self,
        query: str,
        limit: int,
        offers: bool = False,
        category: str | None = None,
        offset: int = 0,
        ids: list[str] | None = None,
        eans: list[str] | None = None,
    ) -> list[Product]:
        filters = []
        if offers:
            # isInOffer:<store> matches nothing in the live index; the leaflet
            # flag and the Netto+ offer flag are what the app shows as offers.
            filters.append("(isInCurrentLeaflet:true OR cpOffer:true)")
        if category:
            names = OFFER_CATEGORIES[category]
            filters.append("(" + " OR ".join(f'categories.lvl0:"{n}"' for n in names) + ")")
        if ids:
            filters.append("(" + " OR ".join(f"objectID:{i}" for i in ids) + ")")
        if eans:
            filters.append("(" + " OR ".join(f"gtin:{e}" for e in eans) + ")")
        params = urlencode(
            {
                "query": query,
                **({"offset": offset, "length": limit} if offset else {"hitsPerPage": limit}),
                "removeWordsIfNoResults": "allOptional",
                "attributesToRetrieve": json.dumps(FIELDS),
                **({"filters": " AND ".join(filters)} if filters else {}),
            }
        )
        body = {"requests": [{"indexName": INDEX, "params": params}]}
        resp = await request(
            self._client, "POST", ALGOLIA, "Netto", headers=ALGOLIA_HEADERS, json=body
        )
        if resp.status_code != 200:
            raise StoreError(f"Netto-søgning fejlede ({resp.status_code}). Prøv igen senere.")
        try:
            hits = resp.json()["results"][0]["hits"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise StoreError("Netto-søgning har ændret format. handle-mcp skal opdateres.") from exc
        return [p for p in (product(h) for h in hits if isinstance(h, dict)) if p]

    async def search(self, query: str, limit: int = 10) -> list[Product]:
        return await self._algolia(query, limit)

    async def offers(
        self, limit: int = 25, category: str | None = None, offset: int = 0
    ) -> list[Product]:
        return await self._algolia("", limit, offers=True, category=category, offset=offset)

    async def _by_ids(self, ids: list[str]) -> list[Product]:
        return await self._algolia("", len(ids), ids=ids) if ids else []

    async def _by_eans(self, eans: list[str]) -> list[Product]:
        """Products by barcode: a receipt line's EAN to the id the list needs."""
        return await self._algolia("", len(eans), eans=eans) if eans else []

    async def terms(self) -> StoreTerms:
        return StoreTerms(
            store=self.name,
            home_delivery=False,
            delivery_fee=None,
            delivery_mode="pickup",
        )

    async def delivery_info(self) -> DeliveryInfo:
        return DeliveryInfo(store=self.name, note=NOTE, delivery_mode="pickup")

    async def delivery_slots(self, days: int = 7) -> list[DeliverySlot]:
        raise NotImplementedError

    async def recipes(self, query: str, limit: int = 5) -> list[Recipe]:
        raise NotImplementedError

    async def recipe(self, recipe_id: str, persons: int | None = None) -> RecipeDetails:
        raise NotImplementedError

    async def featured_recipes(self, limit: int = 20) -> list[Recipe]:
        raise NotImplementedError

    async def recipes_by_tag(
        self, tags: list[str], category: str | None = None, limit: int = 20, offset: int = 0
    ) -> list[Recipe]:
        raise NotImplementedError

    async def recipe_ingredients(self, recipe_id: str) -> list[str]:
        raise NotImplementedError

    async def nutrition(self, product_ids: list[str]) -> list[ProductNutrition]:
        raise NotImplementedError
