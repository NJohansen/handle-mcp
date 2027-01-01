"""Netto: Algolia search with prices, PKCE login, the shared list as cart (ADR 0027)."""

import asyncio
import json
import pathlib
from decimal import Decimal
from urllib.parse import parse_qs

import httpx
import pytest

from handle_mcp import stores as registry
from handle_mcp.stores.netto import NettoStore, product
from handle_mcp.stores.netto.auth import code_from_callback, login_url, share_from_link
from handle_mcp.stores.netto.shopping_list import PAUSE

FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "netto" / "search_minimaelk.json"
MILK = "93002000001-EA"


def run(coro):
    return asyncio.run(coro)


def store(handler) -> NettoStore:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return NettoStore(client=client)


def test_product_reads_price_in_ore_and_offer_price_wins():
    hits = json.loads(FIXTURE.read_text())["results"][0]["hits"]
    milk, offer = (product(h) for h in hits)
    assert milk.price == Decimal("10.60") and milk.unit_price == Decimal("10.60")
    assert milk.unit == "l" and milk.size == "1 l" and milk.brand == "Egelykke"
    assert milk.ean == "5760466994613" and not milk.on_offer
    assert milk.category == "Mejeri & køl > Mejeri > Mælk > Minimælk"
    assert offer.price == Decimal("10.00") and offer.before_price == Decimal("11.60")
    assert offer.on_offer and offer.unit_price is None


def test_search_asks_the_netto_index_with_an_honest_user_agent():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["ua"] = req.headers["user-agent"]
        body = json.loads(req.content)
        seen["index"] = body["requests"][0]["indexName"]
        seen["params"] = parse_qs(body["requests"][0]["params"])
        return httpx.Response(200, json=json.loads(FIXTURE.read_text()))

    found = run(store(handler).search("minimælk", 5))
    assert [p.id for p in found] == [MILK, "93001800001-EA"]
    assert seen["index"] == "prod_NETTO_PRODUCTS"
    assert "handle-mcp" in seen["ua"]  # ADR 0021: never dressed as the app
    assert "storeData.7701" in seen["params"]["attributesToRetrieve"][0]


def test_login_url_needs_email_and_code_comes_from_the_fragment():
    url = login_url("a@example.com", "verifier", "nonce")
    assert "emailOrPhone=a%40example.com" in url and "code_challenge_method=S256" in url
    assert "verifier" not in url
    assert code_from_callback("http://localhost/#id_token=x&code=abc") == "abc"
    assert code_from_callback("abc") == "abc"
    with pytest.raises(registry.StoreError):
        code_from_callback("http://localhost/#id_token=x")
    assert share_from_link("https://netto.dk/x?sharedListId=L&shareCode=C") == ("L", "C")


class FakeList:
    """Firestore listItems plus the Algolia price lookup, in memory."""

    def __init__(self) -> None:
        self.docs: dict[str, dict] = {
            "text1": {
                "itemName": {"stringValue": "Mælk"},
                "qty": {"doubleValue": 1},
                "checked": {"booleanValue": False},
            },
            "done1": {
                "itemName": {"stringValue": "Brød"},
                "qty": {"doubleValue": 1},
                "checked": {"booleanValue": True},
                "algoliaObjectId": {"stringValue": "bread"},
            },
        }
        self.calls: list[str] = []

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req.method)
        if "algolia" in str(req.url):
            return httpx.Response(200, json=json.loads(FIXTURE.read_text()))
        parts = req.url.path.split("/")
        if req.method == "GET":
            docs = [
                {"name": f"projects/x/documents/listItems/{i}", "fields": f}
                for i, f in self.docs.items()
            ]
            return httpx.Response(200, json={"documents": docs})
        if req.method == "POST":
            doc_id = req.url.params["documentId"]
            self.docs[doc_id] = json.loads(req.content)["fields"]
            return httpx.Response(200, json={})
        doc_id = parts[-1]
        if req.method == "PATCH":
            self.docs[doc_id].update(json.loads(req.content)["fields"])
            return httpx.Response(200, json={})
        if req.method == "DELETE":
            self.docs.pop(doc_id, None)
            return httpx.Response(200, json={})
        return httpx.Response(405)


def logged_in(fake: FakeList) -> NettoStore:
    s = store(fake.handle)
    s._session = {"access_token": "a", "shared_list_id": "list1", "application_id": "app1"}
    s._email = "a@example.com"
    return s


def test_cart_is_the_list_and_free_text_is_counted_not_touched(monkeypatch):
    monkeypatch.setattr("handle_mcp.stores.netto.shopping_list.PAUSE", 0)
    fake = FakeList()
    s = logged_in(fake)
    cart = run(s.get_cart())
    assert cart.lines == [] and cart.total == Decimal(0)
    assert any("tekst uden pris" in w for w in cart.warnings)
    assert cart.delivery_mode == "pickup"

    result = run(s.set_quantities({MILK: 2}))
    assert result[0].ok and result[0].applied == 2
    assert "done1" not in fake.docs  # ticked off: bought, removed on write
    assert "text1" in fake.docs  # the human's own line stays
    cart = run(s.get_cart())
    assert cart.lines[0].quantity == 2 and cart.total == Decimal("21.20")

    result = run(s.set_quantities({MILK: 1}))
    assert result[0].ok
    result = run(s.set_quantities({MILK: 0}))
    assert result[0].ok and run(s.get_cart()).lines == []
    assert PAUSE > 0  # writes keep a human pace in production


def test_refresh_rotates_and_saves(monkeypatch):
    saved = {}
    monkeypatch.setattr(
        "handle_mcp.stores.netto.auth.save_session",
        lambda store, email, session, **kw: saved.update(session),
    )
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        if req.url.path == "/token":
            form = parse_qs(req.content.decode())
            assert form["grant_type"] == ["refresh_token"]
            return httpx.Response(
                200, json={"access_token": "new", "refresh_token": "rotated", "id_token": "id"}
            )
        if req.headers.get("authorization") == "Bearer old":
            return httpx.Response(401, json={})
        return httpx.Response(200, json={"status": "success", "sharedListId": "L2"})

    s = store(handler)
    s._session = {"access_token": "old", "refresh_token": "r1", "application_id": "app1"}
    s._email = "a@example.com"
    run(s._share())
    assert s._session["access_token"] == "new" and saved["refresh_token"] == "rotated"
    assert s._session["shared_list_id"] == "L2"
    assert calls.count("/token") == 1  # refreshed once, never retried blindly


def test_terms_say_no_delivery():
    terms = run(store(lambda req: httpx.Response(500)).terms())
    assert not terms.home_delivery and terms.delivery_mode == "pickup"
    with pytest.raises(NotImplementedError):
        run(store(lambda req: httpx.Response(500)).delivery_slots())


def test_receipts_are_orders_with_lines():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/receipt/details"):
            assert req.url.params["receiptId"] == "r1"
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "r1",
                        "postingDate": 1775000000,
                        "lineItems": [
                            {
                                "ean": "5760466994613",
                                "articleDescription": "Minimælk",
                                "qtyInSalesUnit": 2,
                                "salesPrice": 21.2,
                            },
                            {
                                "articleNumber": 42,
                                "articleDescription": "Rugbrød",
                                "qtyInSalesUnit": 1,
                                "salesPrice": 15,
                            },
                        ],
                    }
                ],
            )
        return httpx.Response(
            200,
            json={
                "receiptsList": [
                    {
                        "groupTitle": "April",
                        "receipts": [
                            {
                                "id": "r1",
                                "storeName": "Netto Åbybro",
                                "postingDate": 1775000000,
                                "salesTotal": 36,
                                "salesTotalTxt": "36,20 kr.",
                            },
                        ],
                    }
                ]
            },
        )

    s = store(handler)
    s._session = {"access_token": "a", "application_id": "app1"}
    orders = run(s.orders())
    assert orders[0].id == "r1" and orders[0].total == Decimal("36.20")
    assert orders[0].status == "Netto Åbybro" and orders[0].placed_at is not None
    order = run(s.order("r1"))
    assert [line.name for line in order.lines] == ["Minimælk", "Rugbrød"]
    assert order.lines[0].quantity == 2 and order.total == Decimal("36.20")


def test_offers_filter_on_leaflet_and_cp_offer_not_is_in_offer():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["params"] = parse_qs(json.loads(req.content)["requests"][0]["params"])
        return httpx.Response(200, json=json.loads(FIXTURE.read_text()))

    run(store(handler).offers(5))
    filters = seen["params"]["filters"][0]
    assert "isInCurrentLeaflet:true" in filters and "cpOffer:true" in filters
    assert "isInOffer" not in filters  # matches 0 products in the live index


def test_code_pasted_alone_with_equals_sign():
    assert code_from_callback("code=abc123") == "abc123"
    assert code_from_callback("  code=abc123&state=x ") == "abc123"


def test_refresh_503_is_not_an_expired_login():
    s = store(lambda req: httpx.Response(503, json={}))
    s._session = {"access_token": "old", "refresh_token": "r1", "application_id": "app1"}
    s._email = "a@example.com"
    with pytest.raises(registry.StoreError, match="503"):
        run(s._refresh("old"))


def test_parallel_refresh_spends_the_token_once(monkeypatch):
    monkeypatch.setattr("handle_mcp.stores.netto.auth.save_session", lambda *a, **k: None)
    monkeypatch.setattr(
        "handle_mcp.stores.netto.auth.load_login",
        lambda name, env=True: (_ for _ in ()).throw(registry.StoreError("none")),
    )
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        return httpx.Response(200, json={"access_token": "new", "refresh_token": "r2"})

    s = store(handler)
    s._session = {"access_token": "old", "refresh_token": "r1", "application_id": "app1"}
    s._email = "a@example.com"

    async def both():
        await asyncio.gather(s._refresh("old"), s._refresh("old"))

    run(both())
    assert calls == ["/token"]  # the second call saw the token had already changed


def test_newer_saved_session_wins_over_memory(monkeypatch):
    monkeypatch.setattr(
        "handle_mcp.stores.netto.auth.load_login",
        lambda name, env=True: {
            "email": "a@example.com",
            "session": {"access_token": "saved", "refresh_token": "r9", "application_id": "app1"},
        },
    )
    s = store(lambda req: httpx.Response(500))
    s._session = {"access_token": "old", "refresh_token": "r1", "application_id": "app1"}
    run(s._refresh("old"))  # adopted, no token call needed
    assert s._session["access_token"] == "saved"


def test_env_vars_do_not_hide_a_saved_netto_login(monkeypatch, tmp_path):
    monkeypatch.setenv("HANDLE_NETTO_EMAIL", "env@example.com")
    monkeypatch.setenv("HANDLE_NETTO_PASSWORD", "secret")
    monkeypatch.setattr(registry, "CONFIG_DIR", tmp_path)
    registry.config_set("netto", "a@example.com", {"access_token": "saved"})
    monkeypatch.setattr(registry, "keychain_get", lambda store: None)
    assert registry.load_login("netto", env=False)["session"] == {"access_token": "saved"}
    with pytest.raises(registry.StoreError, match="--app"):
        registry.config_delete("netto")
        registry.load_login("netto", env=False)


def test_one_bad_product_does_not_stop_the_rest(monkeypatch):
    monkeypatch.setattr("handle_mcp.stores.netto.shopping_list.PAUSE", 0)
    fake = FakeList()
    s = logged_in(fake)
    results = run(s.set_quantities({"unknown-id": 1, MILK: 2}))
    by_id = {r.product_id: r for r in results}
    assert not by_id["unknown-id"].ok and "kender ikke" in (by_id["unknown-id"].message or "")
    assert by_id[MILK].ok and by_id[MILK].applied == 2


def test_items_follow_next_page_token(monkeypatch):
    monkeypatch.setattr("handle_mcp.stores.netto.shopping_list.PAUSE", 0)
    pages = []

    def handler(req: httpx.Request) -> httpx.Response:
        if "algolia" in str(req.url):
            return httpx.Response(200, json=json.loads(FIXTURE.read_text()))
        token = req.url.params.get("pageToken")
        pages.append(token)
        doc = {
            "name": f"projects/x/documents/listItems/{token or 'first'}",
            "fields": {
                "itemName": {"stringValue": "Minimælk"},
                "qty": {"doubleValue": 1},
                "checked": {"booleanValue": False},
                "algoliaObjectId": {"stringValue": MILK},
            },
        }
        body = {"documents": [doc]}
        if token is None:
            body["nextPageToken"] = "page2"
        return httpx.Response(200, json=body)

    s = store(handler)
    s._session = {"access_token": "a", "shared_list_id": "list1", "application_id": "app1"}
    cart = run(s.get_cart())
    assert pages == [None, "page2"]
    assert cart.lines[0].quantity == 2  # both pages read


def test_create_409_is_success_and_unpriced_warns(monkeypatch):
    monkeypatch.setattr("handle_mcp.stores.netto.shopping_list.PAUSE", 0)
    fake = FakeList()
    real = fake.handle

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and "firestore" in str(req.url):
            real(req)  # it landed...
            return httpx.Response(409, json={})  # ...but the answer says conflict
        return real(req)

    s = store(handler)
    s._session = {"access_token": "a", "shared_list_id": "list1", "application_id": "app1"}
    result = run(s.set_quantities({MILK: 1}))
    assert result[0].ok

    fake.docs["ghost"] = {
        "itemName": {"stringValue": "Spøgelse"},
        "qty": {"doubleValue": 1},
        "checked": {"booleanValue": False},
        "algoliaObjectId": {"stringValue": "not-in-index"},
    }
    cart = run(logged_in(fake).get_cart())
    assert any("ingen pris" in w for w in cart.warnings)


def test_receipt_lines_carry_object_id_and_weighed_qty_is_one():
    def handler(req: httpx.Request) -> httpx.Response:
        if "algolia" in str(req.url):
            params = parse_qs(json.loads(req.content)["requests"][0]["params"])
            assert "gtin:5760466994613" in params["filters"][0]
            return httpx.Response(200, json=json.loads(FIXTURE.read_text()))
        return httpx.Response(
            200,
            json=[
                {
                    "id": "r1",
                    "lineItems": [
                        {
                            "ean": "5760466994613",
                            "articleDescription": "Minimælk",
                            "qtyInSalesUnit": 0.5,
                            "salesPrice": 10.6,
                        },
                    ],
                }
            ],
        )

    s = store(handler)
    s._session = {"access_token": "a", "application_id": "app1"}
    order = run(s.order("r1"))
    assert order.lines[0].product_id == MILK  # buyable again, not the EAN
    assert order.lines[0].quantity == 1  # 0,5 kg is one pack, never 0
