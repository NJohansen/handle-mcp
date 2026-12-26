"""REMA 1000's past orders, against a fake API. The fields are the ones REMA's webshop reads
(docs/research.md, 2026-12-25): not a captured answer yet."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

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


def order(oid: int, day: str, status: str = "completed", **more) -> dict:
    pickup = {
        "date": day,
        "from_time": f"{day}T15:00:00Z",
        "to_time": f"{day}T17:00:00Z",
        "store": {"id": 263, "address": "Testvej 1", "phone": "11111111", "city": "Aalborg"},
    }
    row = {"id": oid, "status": status, "total_price": 249.5, "items_count": 3}
    return row | {"comment": "Ring på 22222222", "fulfillment": {"pickup": pickup}} | more


def item(pid: int, name: str, n: int, price: float, **more) -> dict:
    line = {"id": pid + 9000, "type": "product", "amount": n, "total_price": price}
    return line | {"sold_out": False, "product": {"id": pid, "name": name}} | more


ITEMS = [
    item(20302, "SØDMÆLK 3,5%", 2, 15.9),
    item(100, "COLA", 1, 13, sold_out=True),
    item(
        200, "RUGBRØD", 1, 10, replacement_total_price=12.5,
        product={"id": 200, "name": "RUGBRØD", "replacement": {"id": 201, "name": "KERNEBRØD"}},
    ),
    {"id": 1, "type": "fee", "name": "Pakkegebyr", "amount": 1, "total_price": 25},
]  # fmt: skip


class FakeOrders:
    def __init__(self) -> None:
        self.open = [order(12, "2026-12-21", "confirmed")]
        self.done = [order(11, "2026-12-12"), order(10, "2026-12-05", "cancelled")]
        self.items = list(ITEMS)
        self.size = 50  # rows on a page
        self.calls: list[httpx.Request] = []

    def page(self, rows: list[dict], req: httpx.Request) -> httpx.Response:
        page, last = int(req.url.params["page"]), max(1, -(-len(rows) // self.size))
        rows = rows[(page - 1) * self.size : page * self.size]
        return httpx.Response(200, json={"data": rows, "meta": {"pagination": {"last_page": last}}})

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        assert req.method == "GET" and req.headers["authorization"] == f"Bearer {TOKEN}"
        assert "payment" not in str(req.url)
        if req.url.path == ORDERS:
            done = {"true": True, "false": False}[req.url.params["filter[completed]"]]
            return self.page(self.done if done else self.open, req)
        if req.url.path == f"{ORDERS}/11":
            return httpx.Response(200, json={"data": self.done[0]})
        if req.url.path == f"{ORDERS}/11/items":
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
        ("12", "Bestilt"),
        ("11", "Afhentet"),
        ("10", "Annulleret"),
    ]
    assert found[1].total == Decimal("249.5") and found[1].lines == []
    assert found[1].delivery_start.isoformat() == "2026-12-12T16:00:00+01:00"
    assert [o.id for o in await store.orders(limit=1)] == ["12"]


async def test_the_limit_is_filled_from_more_pages(store, api):
    api.size = 1
    assert [o.id for o in await store.orders(limit=3)] == ["12", "11", "10"]


async def test_lines_are_what_was_bought(store):
    found = await store.order("11")
    assert [(li.product_id, li.name, li.quantity, li.line_total) for li in found.lines] == [
        ("20302", "SØDMÆLK 3,5%", 2, Decimal("15.9")),
        ("201", "KERNEBRØD", 1, Decimal("12.5")),  # the replacement, not the rugbrød
    ]  # the sold-out cola and the packing fee are no products bought


async def test_every_page_of_lines(store, api):
    api.items = [item(i, f"VARE {i}", 1, 5) for i in range(1, 121)]
    assert len((await store.order("11")).lines) == 120


async def test_no_personal_data_in_the_answer(store):
    text = str(app._out({"orders": await store.orders(), "order": await store.order("11")}))
    assert "Testvej" not in text and "11111111" not in text and "22222222" not in text


async def test_unknown_facts_are_not_guessed(store, api):
    api.open = []
    api.done = [order(9, "2026-12-01", "on_hold", total_price=None, fulfillment=None)]
    found = (await store.orders())[0]
    assert (found.status, found.total, found.delivery_start) == ("on_hold", None, None)
    api.items = [item(1, "VARE", 1, 5, total_price=None)]
    api.done = [order(11, "2026-12-12")]
    with pytest.raises(StoreError, match="ændret sit svar"):
        await store.order("11")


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
