"""REMA 1000's past orders, against a fake API with a real, redacted answer
(tests/fixtures/rema1000/README.md)."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from handle_mcp import app
from handle_mcp import stores as registry
from handle_mcp.stores import StoreError
from handle_mcp.stores.rema1000 import Rema1000Store
from tests.test_rema1000_login import jwt

NOW = datetime(2026, 12, 20, 9, tzinfo=UTC)
TOKEN = jwt(NOW + timedelta(hours=1), sub=4242)
ORDERS = "/api/v3/users/4242/orders"
FIXTURES = Path(__file__).parent / "fixtures" / "rema1000"


def rows(name: str) -> list[dict]:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))["data"]


def swapped() -> dict:
    """A product REMA swapped. The shape is from the webshop's code: not seen live yet."""
    product = {"id": 200, "name": "RUGBRØD", "replacement": {"id": 201, "name": "KERNEBRØD"}}
    return rows("order_items")[0] | {
        "product": product,
        "total_price": 10,
        "replacement_total_price": 12.5,
    }


class FakeOrders:
    def __init__(self) -> None:
        self.done = rows("orders")
        newest = {"id": 1003, "status": "confirmed", "placed_at": "2026-12-19T08:00:00Z"}
        self.open = [self.done[0] | newest]
        self.items = rows("order_items")
        self.size = 50  # rows on a page
        self.calls: list[httpx.Request] = []

    def page(self, found: list[dict], req: httpx.Request) -> httpx.Response:
        page, last = int(req.url.params["page"]), max(1, -(-len(found) // self.size))
        part = found[(page - 1) * self.size : page * self.size]
        return httpx.Response(200, json={"data": part, "meta": {"pagination": {"last_page": last}}})

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        assert req.method == "GET" and req.headers["authorization"] == f"Bearer {TOKEN}"
        assert "payment" not in str(req.url)
        if req.url.path == ORDERS:
            done = {"true": True, "false": False}[req.url.params["filter[completed]"]]
            return self.page(self.done if done else self.open, req)
        if req.url.path == f"{ORDERS}/1002":
            return httpx.Response(200, json={"data": self.done[0]})
        if req.url.path == f"{ORDERS}/1002/items":
            return self.page(self.items, req)
        return httpx.Response(404, json={"message": "not found"})


@pytest.fixture
def api():
    return FakeOrders()


@pytest.fixture
def store(api, monkeypatch):
    s = Rema1000Store(client=httpx.AsyncClient(transport=httpx.MockTransport(api.handle)))
    monkeypatch.setattr(s, "_now", lambda: NOW)
    session = {"access_token": TOKEN, "refresh_token": "r1", "store_ids": "263"}
    registry.keychain_set("rema1000", "a@example.com", session)
    return s


async def test_open_and_finished_orders_newest_first(store):
    found = await store.orders()
    assert [(o.id, o.status) for o in found] == [
        ("1003", "Bestilt"),
        ("1002", "Afhentet"),
        ("1001", "Afhentet"),
    ]
    assert found[1].total == Decimal("106.95") and found[1].lines == []
    assert found[1].placed_at.isoformat() == "2026-12-01T20:15:00+01:00"
    assert found[1].delivery_start.isoformat() == "2026-12-02T16:00:00+01:00"
    assert [o.id for o in await store.orders(limit=1)] == ["1003"]


async def test_the_limit_is_filled_from_more_pages(store, api):
    api.size = 1
    assert [o.id for o in await store.orders(limit=3)] == ["1003", "1002", "1001"]


async def test_lines_are_what_was_bought(store):
    found = await store.order("1002")
    assert [(li.product_id, li.name, li.quantity, li.line_total) for li in found.lines] == [
        ("83577", "PEANUTBUTTER", 1, Decimal("24.95")),
        ("306958", "RØDLØG", 1, Decimal(5)),
    ]  # the two sold-out products and the two fees are nothing the human got
    # REMA's total is the order as placed: 29.95 + 27 sold out + 50 in fees
    assert found.total == Decimal("29.95") + 27 + 50


async def test_a_swapped_product_is_the_one_you_got(store, api):
    api.items = [swapped()]
    line = (await store.order("1002")).lines[0]
    assert (line.product_id, line.name, line.line_total) == ("201", "KERNEBRØD", Decimal("12.5"))


async def test_every_page_of_lines(store, api):
    api.items = rows("order_items")[:1] * 120
    assert len((await store.order("1002")).lines) == 120


async def test_no_personal_data_in_the_answer(store):
    text = str(app._out({"orders": await store.orders(), "order": await store.order("1002")}))
    for personal in ("Testvej", "Testby", "Testesen", "11111111", "4242"):
        assert personal not in text


async def test_unknown_facts_are_not_guessed(store, api):
    odd = {"status": "on_hold", "total_price": None, "placed_at": None, "fulfillment": None}
    api.open, api.done = [], [api.done[0] | odd]
    found = (await store.orders())[0]
    assert (found.status, found.total) == ("on_hold", None)
    assert found.placed_at is None and found.delivery_start is None
    api.items = [api.items[0] | {"total_price": None}]
    with pytest.raises(StoreError, match="ændret sit svar"):
        await store.order("1002")


@pytest.mark.parametrize("bad", ["", "0", "11/items", "../7", "11?include=payment", "abc"])
async def test_only_a_number_goes_into_the_url(store, api, bad):
    with pytest.raises(StoreError, match="skal være tal"):
        await store.order(bad)
    assert api.calls == []


async def test_an_order_that_is_not_there(store):
    with pytest.raises(StoreError, match="Fandt ikke ordre 99"):
        await store.order("99")


async def test_no_orders(store, api):
    api.open = api.done = []
    assert await store.orders() == []
