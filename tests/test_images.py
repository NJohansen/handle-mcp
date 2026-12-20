"""Product pictures: the store's own link, in an answer only when the caller asks (ADR 0024)."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from handle_mcp import server
from handle_mcp import stores as registry
from handle_mcp.models import IMAGES, Product, picture, pictures
from handle_mcp.privacy import jsonable
from handle_mcp.stores.bilkatogo import BilkaStore
from handle_mcp.stores.nemlig import NemligStore
from handle_mcp.stores.rema1000 import product as rema_product
from tests.test_compare import CatalogStore

FIXTURES = Path(__file__).parent / "fixtures"
LINK = "https://billeder.example/rugbroed.jpg"


def fixture(store: str, name: str) -> dict:
    return json.loads((FIXTURES / store / f"{name}.json").read_text())


class Shop(CatalogStore):
    name = "nemlig"
    catalog = [  # noqa: RUF012
        Product("nemlig", "1", "Rugbrød 1 kg", Decimal("22.00"), size="1 kg", image=LINK),
        Product("nemlig", "2", "Rugbrød med kerner 1 kg", Decimal("25.00"), size="1 kg"),
    ]


@pytest.fixture
def shop(monkeypatch):
    monkeypatch.setattr(registry, "STORES", {"nemlig": Shop})


@pytest.mark.parametrize("link", [None, "", 7, ["https://a"], "http://a/b.jpg", "//a/b.jpg"])
def test_only_an_https_link_is_a_picture(link):
    assert picture(link) is None


def test_an_https_link_is_kept_as_the_store_wrote_it():
    assert picture(LINK) == LINK


async def test_search_has_no_image_unless_asked(shop):
    plain = await server.search_products("rugbrød", ["nemlig"])
    assert all("image" not in p for p in plain["nemlig"])


async def test_search_with_images_has_the_link_or_null(shop):
    asked = await server.search_products("rugbrød", ["nemlig"], images=True)
    assert [p["image"] for p in asked["nemlig"]] == [LINK, None]
    assert not IMAGES.get()  # the next call starts without pictures again


async def test_compare_has_no_image_unless_asked(shop):
    line = (await server.compare_basket(["rugbrød 1 kg"]))["stores"]["nemlig"]["lines"][0]
    assert "image" not in line["product"]
    assert all("image" not in c for c in line["candidates"])


async def test_compare_with_images_has_the_link_on_the_product_and_the_candidates(shop):
    answer = await server.compare_basket(["rugbrød 1 kg"], images=True)
    line = answer["stores"]["nemlig"]["lines"][0]
    assert line["product"]["image"] == LINK
    first, second = line["candidates"]
    assert first["image"] == LINK
    assert "image" not in second  # an unknown fact is left out of a candidate
    assert not IMAGES.get()


def test_a_product_inside_another_answer_has_no_image_unless_asked():
    bread = Product("nemlig", "1", "Rugbrød", Decimal("22.00"), image=LINK)
    assert "image" not in jsonable(bread)
    assert "image" not in jsonable({"hits": [bread]})["hits"][0]
    with pictures(True):
        assert jsonable(bread)["image"] == LINK


def test_nemlig_reads_the_primary_image():
    hit = fixture("nemlig", "match_broccoli")["Products"]["Products"][0]
    assert hit["PrimaryImage"].startswith("https://")
    assert NemligStore.__new__(NemligStore)._product(hit).image == hit["PrimaryImage"]
    assert NemligStore.__new__(NemligStore)._product({**hit, "PrimaryImage": None}).image is None


def test_rema_reads_the_medium_picture():
    hit = fixture("rema1000", "search_milk")["data"][0]
    assert rema_product(hit).image is None  # this capture has no pictures
    sizes = {  # the shape REMA answered on 2026-12-20
        "small": "https://rema-product-images.digital.rema1000.dk/20302/small.jpg",
        "medium": "https://rema-product-images.digital.rema1000.dk/20302/medium.jpg",
        "large": "https://rema-product-images.digital.rema1000.dk/20302/large.jpg",
    }
    assert rema_product({**hit, "images": [sizes]}).image == sizes["medium"]
    assert rema_product({**hit, "images": "nej"}).image is None
    assert rema_product({**hit, "images": [{"small": sizes["small"]}]}).image is None


def test_bilka_reads_the_first_picture():
    hits = fixture("bilkatogo", "algolia_products")["hits"]
    hit = next(h for h in hits if h.get("images"))
    assert BilkaStore.__new__(BilkaStore)._product(hit, "1653").image == hit["images"][0]
    assert BilkaStore.__new__(BilkaStore)._product({**hit, "images": []}, "1653").image is None
