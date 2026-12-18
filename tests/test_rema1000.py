"""REMA 1000 adapter against a fake backend (httpx.MockTransport). No network."""

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from mcp import Client

from handle_mcp import compare, server
from handle_mcp import stores as registry
from handle_mcp.models import DeliveryInfo

# STORES is the real dict: conftest swaps in fakes later
from handle_mcp.stores import OFFER_CATEGORIES, STORES, StoreError
from handle_mcp.stores import rema1000 as rema_module
from handle_mcp.stores.rema1000 import DEPARTMENTS, NOTE, Rema1000Store, product
from handle_mcp.verdict import verdict

FIXTURES = Path(__file__).parent / "fixtures" / "rema1000"
NOW = datetime(2026, 11, 10, 12, tzinfo=UTC)  # inside the offer week in offers.json


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class FakeRema:
    def __init__(self, answers=None) -> None:
        self.requests: list[httpx.Request] = []
        self.answers = answers or {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        params = request.url.params
        if params.get("filter[departments]"):
            return httpx.Response(200, json=fixture("offers_department"))
        if params.get("filter[labels]") == "9001":
            return httpx.Response(200, json=fixture("offers"))
        key = params.get("query")
        if key in self.answers:
            return self.answers[key]
        return httpx.Response(200, json=fixture("search_milk"))


class _Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW


@pytest.fixture(autouse=True)
def _in_the_offer_week(monkeypatch):
    """The store reads the clock. Without this, the tests fail when the fixture's week ends."""
    monkeypatch.setattr(rema_module, "datetime", _Clock)


@pytest.fixture
def fake():
    return FakeRema()


@pytest.fixture
def store(fake):
    client = httpx.AsyncClient(transport=httpx.MockTransport(fake.handle))
    return Rema1000Store(client=client)


def test_registered():
    assert STORES["rema1000"] is Rema1000Store


def test_product_fields():
    milk = product(fixture("search_milk")["data"][0], NOW)
    assert milk.store == "rema1000" and milk.id == "20302"
    assert milk.name == "SØDMÆLK 3,5%"  # as REMA writes it
    assert milk.price == Decimal("7.95") and milk.unit_price == Decimal("15.9")
    assert (milk.size, milk.brand, milk.unit) == ("0.5 LTR.", "ARLA", "l")
    assert milk.ean == "5700426101026"
    assert milk.category == "Mejeri > Mælk m.v."
    assert not milk.on_offer and milk.offer_text is None and milk.before_price is None


def test_offer_fields():
    bread = product(fixture("offers")["data"][0], NOW)
    assert bread.on_offer and bread.campaign == "Avisvare"
    assert bread.price == Decimal(10) and bread.before_price == Decimal("22.5")
    assert bread.offer_until == date(2026, 11, 14)
    assert bread.max_per_order == 6
    assert bread.price_over_limit == Decimal("22.50")
    assert bread.offer_text == "Avisvare, maks 6 stk. (derefter 22,50 kr)"


def test_offer_ended_uses_the_next_period():
    bread = product(fixture("offers")["data"][0], datetime(2026, 11, 16, tzinfo=UTC))
    assert not bread.on_offer and bread.price == Decimal("22.5") and bread.offer_until is None
    assert bread.price_over_limit is None


def test_offer_limit_is_priced_without_a_later_period():
    hit = fixture("offers")["data"][0]
    hit["prices"] = hit["prices"][:1]
    bread = product(hit, NOW)
    assert bread.before_price is None
    line = compare.best_match("7 x rugbrød", [bread])
    assert (line.quantity, line.line_total) == (7, Decimal("82.50"))
    assert server._out(line)["product"]["price_over_limit"] == "22.50"


def test_offer_limit_price_is_distinct_from_the_price_after_the_offer():
    hit = fixture("offers")["data"][0]
    hit["prices"][1]["price"] = 25
    bread = product(hit, NOW)
    assert (bread.price_over_limit, bread.before_price) == (Decimal("22.50"), Decimal(25))
    assert compare.best_match("6 x rugbrød", [bread], date(2026, 11, 14)).line_total == Decimal(60)
    assert compare.best_match("7 x rugbrød", [bread], date(2026, 11, 14)).line_total == Decimal(
        "82.50"
    )
    assert compare.best_match("7 x rugbrød", [bread], date(2026, 11, 15)).line_total == Decimal(175)


@pytest.mark.parametrize(
    ("quantity", "delivery_day", "total"),
    [
        (1, None, "20.00"),
        (6, date(2026, 11, 14), "120.00"),
        (7, date(2026, 11, 14), "157.95"),
        (9, None, "233.85"),
        (7, date(2026, 11, 15), "315.00"),
    ],
)
async def test_offer_limit_through_mcp(store, fake, monkeypatch, quantity, delivery_day, total):
    answer = fixture("offers")
    answer["data"] = answer["data"][:1]
    answer["meta"]["pagination"]["last_page"] = 1
    prices = answer["data"][0]["prices"]
    prices[0]["price"] = 20
    prices[0]["price_over_max_quantity"] = 37.95
    prices[1]["price"] = 45
    fake.answers["rugbrød"] = httpx.Response(200, json=answer)

    async def delivery_info():
        return DeliveryInfo("rema1000", next_available=delivery_day)

    monkeypatch.setattr(store, "delivery_info", delivery_info)
    monkeypatch.setattr(registry, "STORES", {"rema1000": lambda: store})
    async with Client(server.mcp, mode="legacy") as client:
        result = await client.call_tool(
            "compare_basket", {"items": [f"{quantity} x rugbrød"], "stores": ["rema1000"]}
        )
    assert not result.is_error
    quote = json.loads("".join(c.text for c in result.content if c.type == "text"))["stores"][
        "rema1000"
    ]
    line = quote["lines"][0]
    assert (line["quantity"], line["line_total"], quote["products_total"]) == (
        quantity,
        total,
        total,
    )
    assert (line["product"]["price_over_limit"], line["product"]["before_price"]) == (
        "37.95",
        "45.00",
    )


def test_no_price_is_skipped():
    assert product({"id": 1, "name": "X", "prices": []}) is None


async def test_search_sends_rema_headers(store, fake):
    hits = await store.search("mælk", limit=2)
    assert [p.name for p in hits] == ["SØDMÆLK 3,5%", "CHOKOLADEKIKS MÆLK"]
    req = fake.requests[0]
    assert req.url.host == "api.digital.rema1000.dk" and req.url.path == "/api/search/products"
    assert req.headers["X-Device"] == "web" and "authorization" not in req.headers
    assert req.method == "GET"


async def test_search_pages_until_limit(fake):
    page = fixture("search_milk")
    page["meta"]["pagination"] |= {"last_page": 2}
    fake.answers["x"] = httpx.Response(200, json=page)
    store = Rema1000Store(httpx.AsyncClient(transport=httpx.MockTransport(fake.handle)))
    hits = await store.search("x", limit=5)
    assert len(hits) == 5 and [r.url.params["page"] for r in fake.requests] == ["1", "2"]


async def test_offers_in_a_category_ask_per_department(store, fake):
    offers = {p.id: p for p in await store.offers(25, "mejeri og æg")}
    asked = sorted(r.url.params["filter[departments]"] for r in fake.requests)
    assert asked == ["60", "70"]  # Mejeri and Ost m.v., at once
    assert all(r.url.params["filter[labels]"] == "9001" for r in fake.requests)
    assert set(offers) == {"60033", "60106", "66038"}  # the same product twice is shown once
    two = await store.offers(2, "frugt og grønt")
    assert [p.id for p in two] == ["60033", "60106"]  # campaigns before a fixed price
    assert list(offers)[-1] == "66038"
    milk = (await store.search("mælk", 1))[0]
    assert not milk.on_offer


async def test_offers_in_a_category_can_be_read_a_page_at_a_time(store):
    everything = [p.id for p in await store.offers(25, "mejeri og æg")]
    assert [p.id for p in await store.offers(2, "mejeri og æg", 1)] == everything[1:3]
    assert await store.offers(2, "mejeri og æg", len(everything)) == []


async def test_one_failing_department_does_not_hide_the_others(fake):
    def handle(request):
        if request.url.params.get("filter[departments]") in ("60", "50"):
            return httpx.Response(404)  # no retry
        return fake.handle(request)

    store = Rema1000Store(httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    assert len(await store.offers(25, "mejeri og æg")) == 3  # Ost m.v. still answers
    with pytest.raises(StoreError):
        await store.offers(25, "frost")  # its only department fails


async def test_a_campaign_on_a_later_page_comes_before_a_fixed_price(fake):
    bread, _, burger = fixture("offers_department")["data"]
    page = fixture("offers_department")["meta"]["pagination"]
    pages = {
        "1": {"data": [burger], "meta": {"pagination": page | {"last_page": 2}}},
        "2": {"data": [bread], "meta": {"pagination": page | {"current_page": 2, "last_page": 2}}},
    }

    def handle(request):
        fake.requests.append(request)
        return httpx.Response(200, json=pages[request.url.params["page"]])

    store = Rema1000Store(httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    assert [p.id for p in await store.offers(1)] == ["60033"]  # the campaign, from page 2
    assert [p.id for p in await store.offers(2)] == ["60033", "66038"]
    assert [p.id for p in await store.offers(1, "brød og kager")] == ["60033"]


def test_an_advertised_leaflet_product_is_an_offer_without_a_price_before():
    hit = fixture("offers_department")["data"][2]  # is_campaign false
    assert product(hit, NOW).on_offer is False  # in a search: a normal price
    burger = product(hit, NOW, advertised=True)  # in the offer list
    assert (burger.on_offer, burger.campaign, burger.before_price) == (True, "Avisvare", None)
    assert (burger.offer_text, burger.max_per_order) == ("Avisvare, fast pris", None)
    assert burger.offer_until == date(2027, 2, 6)
    bread = product(fixture("offers_department")["data"][0], NOW)  # a campaign, as before
    assert bread.offer_text == "Avisvare, maks 6 stk. (derefter 22,50 kr)"
    assert set(DEPARTMENTS) == set(OFFER_CATEGORIES)


async def test_offers(store, fake):
    offers = await store.offers(limit=10)
    assert offers and all(p.on_offer for p in offers)
    assert fake.requests[0].url.params["sort"] == "department"


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(200, text="<html>Vent venligst</html>"),  # a queue or bot page
        httpx.Response(403, text="nej"),
        httpx.Response(200, json={"error": "x"}),
    ],
)
async def test_odd_answers_are_clear_errors(fake, answer):
    fake.answers["x"] = answer
    store = Rema1000Store(httpx.AsyncClient(transport=httpx.MockTransport(fake.handle)))
    with pytest.raises(StoreError, match="REMA 1000"):
        await store.search("x")


async def test_pickup_only_terms(store):
    terms = await store.terms()
    assert not terms.home_delivery and terms.delivery_mode == "pickup"
    info = await store.delivery_info()
    assert info.note == NOTE and "pakkegebyr" in NOTE


async def test_not_yet(store):
    with pytest.raises(NotImplementedError):
        await store.orders()


async def test_compare_says_pickup_and_missing_fee(fake):
    fake.answers["hakket oksekød"] = httpx.Response(200, json=fixture("search_oksekod"))
    store = Rema1000Store(httpx.AsyncClient(transport=httpx.MockTransport(fake.handle)))
    quote = await compare.quote(store, ["hakket oksekød 400 g"])
    assert quote.notes == [NOTE]  # no "Afhentning i None", no "ikke sat til hjemlevering"
    assert quote.delivery_mode == "pickup" and quote.fees == {}
    assert quote.unknown_fee == "pakkegebyret ved Køb & Hent"  # as the note says, store or not
    # "HK." is hakket, and the 35 % grønt blend loses to plain minced beef.
    assert quote.lines[0].product.name == "HK. OKSEKØD 15-18%"


def test_verdict_says_cheapest_is_pickup():
    def quote(name, mode, total, unknown_fee=None):
        return compare.BasketQuote(
            store=name,
            lines=[compare.BasketLine("mælk", 1, None, Decimal(total), True, None)],
            missing=[],
            products_total=Decimal(total),
            fees={},
            total=Decimal(total),
            minimum_order=None,
            minimum_met=None,
            notes=[],
            delivery_mode=mode,
            pickup_store=None,
            unknown_fee=unknown_fee,
        )

    result = verdict(
        {"rema1000": quote("rema1000", "pickup", 8), "nemlig": quote("nemlig", "home", 9)}
    )
    assert result["cheapest"] == "rema1000" and "afhentning" in result["summary"]
    assert "inkl. gebyrer" in result["summary"] and "fees_unknown" not in result

    fee = "pakkegebyret ved Køb & Hent"  # REMA does not tell it: never "inkl. gebyrer"
    stores = {
        "rema1000": quote("rema1000", "pickup", 8, fee),
        "nemlig": quote("nemlig", "home", 9),
        "bilkatogo": quote("bilkatogo", "home", 10),
    }
    result = verdict(stores)
    assert result["fees_unknown"] == {"rema1000": fee}
    assert "rema1000 (8 kr. uden pakkegebyret ved Køb & Hent" in result["summary"]
    assert "Billigst med kendte gebyrer: nemlig (9 kr.)." in result["summary"]
    assert "inkl. gebyrer" not in result["summary"]

    result = verdict({"rema1000": stores["rema1000"], "x": quote("x", "pickup", 9, fee)})
    assert "kendte gebyrer" not in result["summary"]  # no store's fees are all known

    stores["nemlig"] = quote("nemlig", "home", 7)  # the winner's fees are all known
    result = verdict(stores)
    assert result["cheapest"] == "nemlig" and "nemlig (7 kr. inkl. gebyrer" in result["summary"]
    assert result["fees_unknown"] == {"rema1000": fee}


async def test_offers_skip_ended_offers_and_still_fill_the_limit(fake):
    page1, page2 = fixture("offers"), fixture("offers")
    for p in page1["data"]:  # the offer week is over: normal price only
        p["prices"] = [p["prices"][1]]
    page1["meta"]["pagination"] |= {"last_page": 2}
    page2["meta"]["pagination"] |= {"current_page": 2, "last_page": 2}
    pages = iter([page1, page2])

    def handle(request):
        fake.requests.append(request)
        return httpx.Response(200, json=next(pages))

    store = Rema1000Store(httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    offers = await store.offers(limit=2)
    assert len(offers) == 2 and all(p.on_offer for p in offers)
    assert len(fake.requests) == 2


def test_comma_blend_only_for_rema():
    from handle_mcp.match import mixed

    rema = {"store": "rema1000", "name": "HK. OKSEKØD, 35% GRØNT"}
    nemlig = {"store": "nemlig", "name": "Skinke, 12% vand"}
    assert mixed(["hakket", "oksekød"], rema) == 1
    assert mixed(["skinke"], nemlig) == 0


def test_every_period_ended_never_shows_an_old_offer():
    late = datetime(2027, 6, 1, tzinfo=UTC)  # after both periods in offers.json
    bread = product(fixture("offers")["data"][0], late)
    assert bread is not None and not bread.on_offer and bread.price == Decimal("22.5")
    only_offer = fixture("offers")["data"][0] | {
        "prices": [fixture("offers")["data"][0]["prices"][0]]
    }
    assert product(only_offer, late) is None


def test_products_carry_remas_own_labels():
    milk, biscuit, skimmed = (product(h, NOW) for h in fixture("search_milk")["data"][:3])
    assert milk.labels == ["Dansk"]
    assert biscuit.labels == ["REMA1000", "Rainforest Alliance"]
    assert skimmed.labels == ["Økologi", "Nøglehul", "Dansk", "Bedre dyrevelfærd 3"]
