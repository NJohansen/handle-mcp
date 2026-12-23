"""Country of origin and nemlig's barcode: as the store names them, null when unknown (ADR 0025)."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from handle_mcp.candidates import brief
from handle_mcp.compare import best_match
from handle_mcp.models import Product
from handle_mcp.stores.bilkatogo.products import SEARCH_FIELDS
from handle_mcp.stores.bilkatogo.products import product as bilka_product
from handle_mcp.stores.nemlig.nutrition import ean, origin, product_nutrition
from handle_mcp.stores.rema1000 import _origin as rema_origin
from handle_mcp.stores.rema1000 import product as rema_product

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(store: str, name: str) -> dict:
    return json.loads((FIXTURES / store / f"{name}.json").read_text(encoding="utf-8"))


def test_bilka_asks_for_the_country_and_reads_the_real_capture():
    assert "countryOfOrigin" in SEARCH_FIELDS
    hits = {h["name"]: h for h in fixture("bilkatogo", "algolia_products")["hits"]}
    bananas, mozzarella = hits["Bananer"], hits["Revet mozzarella 22% fedt"]
    sid = next(iter(bananas["storeData"]))
    assert bilka_product(bananas, sid).origin == ["Colombia"]
    assert bilka_product(mozzarella, sid).origin is None  # [] in the capture: not said
    mix = bananas | {"countryOfOrigin": ["Danmark", "Holland", "Tyskland"]}
    assert bilka_product(mix, sid).origin == ["Danmark", "Holland", "Tyskland"]


def test_rema_reads_the_country_from_its_info_text():
    assert rema_origin("Oprindelsesland: Spanien") == ["Spanien"]
    assert rema_origin("Sort: Elstar\nOprindelsesland: Italien, Spanien") == ["Italien", "Spanien"]
    assert rema_origin("Oprindelsesland: Se varen") is None  # on the pack: not known here
    assert rema_origin("Fangstområde: Norge") is None  # a catch area is no country of origin
    assert rema_origin("") is None and rema_origin(None) is None


def test_a_rema_product_carries_its_origin():
    hit = fixture("rema1000", "search_oksekod")["data"][0]
    assert rema_product(hit).origin is None  # the capture has no info text
    cucumber = hit | {"info": "Oprindelsesland: Spanien", "origin_country": "ES"}
    assert rema_product(cucumber).origin == ["Spanien"]


def test_nemlig_page_gives_the_country_from_the_real_capture():
    steak = fixture("nemlig", "product_details_flanksteak")
    cocoa = fixture("nemlig", "product_details_cocio")
    assert product_nutrition("1", steak).origin == ["Irland"]
    assert product_nutrition("2", cocoa).origin is None  # "Produceret i Danmark" is a label
    assert origin("**Type:** Æble\n\n**Oprindelsesland:** Italien og Spanien") == [
        "Italien",
        "Spanien",
    ]


def _page(gtin: object) -> dict:
    return {
        "structuredData": {"@graph": [{"@type": "WebPage"}, {"@type": "Product", "gtin": gtin}]}
    }


def test_nemlig_ean_is_the_pages_gtin_and_never_its_own_number():
    assert ean(_page("5711865714562")) == "5711865714562"  # live 2026-12-18, frozen cod
    assert ean(_page("05711865714562")) == "5711865714562"  # GTIN-14 with a leading zero
    assert ean(_page("00000000539616")) is None  # loose cucumber: nemlig's own number
    assert ean(_page("2512345678901")) is None  # a store's in-house code
    assert ean(_page(None)) is None and ean({}) is None
    steak = fixture("nemlig", "product_details_flanksteak")
    assert product_nutrition("1", steak).ean is None  # the capture has no structuredData
    assert product_nutrition("1", steak | _page("5711865714562")).ean == "5711865714562"


def test_candidates_show_the_origin_only_when_known():
    spain = Product("bilkatogo", "1", "Agurk", Decimal("8.00"), size="1 stk", origin=["Spanien"])
    plain = Product("bilkatogo", "2", "Agurk", Decimal("9.00"), size="1 stk")
    assert brief("agurk", best_match("agurk", [spain]))["origin"] == ["Spanien"]
    assert "origin" not in brief("agurk", best_match("agurk", [plain]))
