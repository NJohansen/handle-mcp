"""Read-only smoke tests against the real stores.

Run: HANDLE_LIVE=1 uv run pytest -m live -s
Needs logins in env vars or ~/.config/handle-mcp/<store>.json.
These tests NEVER change the cart.
"""

import functools
import os

import pytest

from handle_mcp import app, compare, recipe_cart, recipe_lines
from handle_mcp.stores import OFFER_CATEGORIES, STORES
from handle_mcp.stores.rema1000.pickup import GateClosed

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("HANDLE_LIVE") != "1", reason="set HANDLE_LIVE=1"),
]


@pytest.fixture(params=sorted(STORES))
def store(request):
    return STORES[request.param]()


def not_yet_skips(test):
    """A store that cannot do a thing yet (REMA 1000's cart), or has no pickup store chosen on
    this machine, skips the test, never fails it."""

    @functools.wraps(test)
    async def run(*args, **kwargs):
        try:
            return await test(*args, **kwargs)
        except NotImplementedError:
            pytest.skip("butikken kan ikke det endnu")
        except GateClosed as exc:
            pytest.skip(str(exc))

    return run


async def test_search(store):
    products = await store.search("minimælk", limit=3)
    assert products and all(p.price > 0 for p in products)


async def test_cheapest_first(store):
    """Stores rank by relevance; sorted search must still find the cheap packs far down."""
    hits = await compare.search(store, "kyllingebryst", 5, "unit_price")
    for p in hits:
        print(f"\n[{store.name}] {p.unit_price} kr/{p.unit} | {p.name} {p.size} | {p.price} kr")
    prices = [p.unit_price for p in hits if p.unit_price is not None]
    assert hits and prices == sorted(prices)


@not_yet_skips
async def test_cart_terms_delivery(store):
    cart = await store.get_cart()
    assert cart.total >= 0
    terms = await store.terms()
    info = await store.delivery_info()
    # Printed so a human can check the facts (no personal data in these fields).
    print(f"\n[{store.name}] hjemlevering={terms.home_delivery} gebyrer={cart.fees}")
    print(
        f"[{store.name}] minimum={cart.minimum_order} nået={cart.minimum_met} advarsler={cart.warnings}"
    )
    print(
        f"[{store.name}] valgt tid={info.chosen_start}-{info.chosen_end} næste ledige={info.next_available}"
    )


@not_yet_skips
async def test_delivery_slots(store):
    """GET only: lists slots, never chooses one. Printed for a human check of the prices."""
    slots = [s for s in await store.delivery_slots(days=3) if s.available]
    assert slots and all(s.end > s.start for s in slots)
    for s in sorted(slots, key=lambda s: s.start)[:12]:
        print(f"\n[{store.name}] {s.start:%a %d/%m %H}-{s.end:%H} {s.kind or ''} {s.price} kr")


async def test_offers(store):
    """Read only. A list can be empty on a given day (offers() leaves it out), so nemlig only
    needs one of its big weekly lists."""
    offers = await store.offers(10)
    lists = {p.campaign for p in offers}
    print(f"\n[{store.name}] {len(offers)} tilbud, lister: {sorted(map(str, lists))}")
    assert offers and all(p.on_offer and p.id and p.name for p in offers)
    assert all(0 < p.price < 2000 for p in offers if p.campaign != "Gratis")
    assert all(p.before_price is None or p.before_price > p.price for p in offers)
    if store.name == "nemlig":
        assert {"Skarp pris", "Priskup"} & lists


async def test_offers_in_every_category(store):
    """Read only. Every shared category must still exist in the store: a renamed sub-page,
    category or department gives an error or nothing. A category can be empty in one week, so
    only the big ones must have offers."""
    for category in OFFER_CATEGORIES:
        offers = await store.offers(100, category)
        names = sorted({str(p.campaign) for p in offers})
        print(f"\n[{store.name}] {category}: {len(offers)} tilbud, {names}")
        assert all(p.on_offer and p.id and p.name for p in offers)
        assert all(p.before_price is None or p.before_price > p.price for p in offers)
        if category in ("kolonial", "drikkevarer"):
            assert offers


async def test_nemlig_add_recipe_dry_run(monkeypatch):
    """add_recipe_to_cart's plan on live data: recipe and cart are read, nothing is written."""
    nemlig = STORES["nemlig"]()

    async def no_writes(*_args, **_kwargs):
        raise AssertionError("the dry run must never write to the cart")

    monkeypatch.setattr(nemlig, "set_quantities", no_writes)
    (first, *_) = await nemlig.featured_recipes(limit=1)
    recipe = await nemlig.recipe(first.url, persons=4)
    lines, skipped = recipe_cart.plan(recipe)
    before = recipe_cart.in_cart(await nemlig.get_cart())
    targets = {pid: before.get(pid, 0) + ln["quantity"] for pid, ln in lines.items()}
    print(f"\n[nemlig] {recipe.name}: {len(lines)} varer, {len(skipped)} sprunget over")
    assert lines and all(1 <= qty <= 50 for qty in targets.values())
    assert all(s["reason"] for s in skipped)


async def test_nemlig_recipes():
    recipes = await STORES["nemlig"]().recipes("kylling karry", limit=3)
    for r in recipes:
        print(f"\n[nemlig] {r.name} | {r.url}")
    assert recipes and all(r.url.startswith("https://www.nemlig.com/") for r in recipes)


async def test_nemlig_featured_recipe_has_products():
    nemlig = STORES["nemlig"]()
    (first, *_) = await nemlig.featured_recipes(limit=1)
    recipe = await nemlig.recipe(first.url, persons=6)
    print(f"\n[nemlig] {first.group}: {recipe.name} | {recipe.persons} pers. | {recipe.total} kr")
    for item in recipe.items:
        p = item.product
        print(
            f"  {'(har du)' if item.have_at_home else ''} {item.ingredient}: {p.name} x{p.quantity}"
        )
    assert recipe.persons == 6 and recipe.total > 0
    assert recipe.method and all(s.steps for s in recipe.method)
    assert recipe.image is None or recipe.image.startswith("https://")
    assert recipe.ingredients_persons is None or 1 <= recipe.ingredients_persons <= 12
    assert any(not i.have_at_home for i in recipe.items)


async def test_bilkatogo_madplan_recipe_has_products():
    bilka = STORES["bilkatogo"]()
    week = await bilka.featured_recipes()
    recipe = await bilka.recipe(week[0].url)
    print(f"\n[bilkatogo] {week[0].group}: {[r.name for r in week]}")
    print(f"[bilkatogo] {recipe.name} | {recipe.persons} pers. | {recipe.total} kr")
    for item in recipe.items:
        print(f"  {item.product.id}: {item.product.name} {item.product.price} kr")
    assert len(week) >= 5 and recipe.ingredients and recipe.method
    assert recipe.items and recipe.total > 0  # the item numbers are found in Algolia


async def test_bilkatogo_recipes_by_category():
    recipes = await STORES["bilkatogo"]().recipes_by_tag([], "aftensmad", limit=10)
    for r in recipes:
        print(f"\n[bilkatogo] {r.group}: {r.name} | {r.url}")
    assert len({r.group for r in recipes}) > 3  # mixed across sub-categories


async def test_rema1000_recipes():
    rema = STORES["rema1000"]()  # public: no login
    found = await rema.recipes("lasagne", limit=3)
    week = await rema.featured_recipes(limit=5)
    kids = await rema.recipes_by_tag(["Mad for børn"], "aftensmad", limit=5)
    recipe = await rema.recipe(week[0].url)
    print(f"\n[rema1000] {week[0].group}: {[r.name for r in week]}")
    print(f"[rema1000] {recipe.name} | {recipe.persons} pers. | {recipe.total} kr")
    for item in recipe.items:
        print(f"  {item.product.id}: {item.product.name} x{item.product.quantity}")
    assert found and week and kids
    assert all(r.url.startswith("https://shop.rema1000.dk/opskrifter/") for r in found + week)
    assert recipe.ingredients and recipe.method and recipe.items and recipe.total > 0


async def test_nemlig_recipes_by_tag():
    recipes = await STORES["nemlig"]().recipes_by_tag(["Familievenlig", "Under 30 min"], limit=5)
    for r in recipes:
        print(f"\n[nemlig] {r.group}: {r.name} | {r.url}")
    assert recipes and all(r.url.startswith("https://www.nemlig.com/maaltider/") for r in recipes)


async def test_nemlig_recipes_in_a_sub_category_and_the_next_page():
    nemlig = STORES["nemlig"]()
    lunch = await nemlig.recipes_by_tag([], "julefrokost", limit=5)  # juleopskrifter/julefrokost
    first = await nemlig.recipes_by_tag([], "aftensmad", limit=10)
    second = await nemlig.recipes_by_tag([], "aftensmad", limit=10, offset=10)
    print(f"\n[nemlig] {lunch[0].group}: {[r.name for r in lunch]}")
    print(f"[nemlig] side 2: {[r.name for r in second]} | tags: {first[0].tags}")
    assert lunch and len(first) == len(second) == 10
    assert not {r.id for r in first} & {r.id for r in second}


async def test_week_plans_in_every_store():
    """`madplan`: nemlig's page of week plans, BilkaToGo's weeks, REMA's leaflet recipes."""
    for name in ("nemlig", "bilkatogo", "rema1000"):
        plans = await STORES[name]().recipes_by_tag([], "madplan", limit=100)
        groups = list(dict.fromkeys(r.group for r in plans))
        print(f"\n[{name}] {len(plans)} opskrifter: {groups}")
        assert plans and all(r.id and r.name and r.group for r in plans)
        assert name == "rema1000" or len(groups) > 1  # this week and earlier weeks
        assert name != "nemlig" or "Ugens madplan" in groups  # a grid of cards on the page


async def test_rema1000_two_tags_and_the_next_page():
    rema = STORES["rema1000"]()
    both = await rema.recipes_by_tag(["Aftensmad", "Mad for børn"], limit=100)
    first = await rema.recipes_by_tag(["Kødfri"], limit=20)
    second = await rema.recipes_by_tag(["Kødfri"], limit=20, offset=20)
    print(f"\n[rema1000] Aftensmad + Mad for børn: {len(both)} opskrifter")
    assert len(both) > 50 and all({"Aftensmad", "Mad for børn"} <= set(r.tags) for r in both)
    assert len(first) == len(second) == 20
    assert not {r.id for r in first} & {r.id for r in second}


async def test_recipes_with_ingredients_in_every_store():
    """`ingredients` and `without`: the ingredient text of each recipe on one small page."""
    for name in ("nemlig", "bilkatogo", "rema1000"):
        store = STORES[name]()
        page = await store.recipes_by_tag([], "aftensmad", limit=10)
        rows = await recipe_lines.with_ingredients(store, page, ["løg"])
        marked = [r for r in rows if r["hits"]]
        print(f"\n[{name}] {len(marked)} af {len(rows)} har løg: {[r['hits'] for r in marked]}")
        assert [r["id"] for r in rows] == [r.id for r in page]  # nothing is removed
        assert all(r["ingredients"] for r in rows)
        assert marked and all("løg" in h.lower() for r in marked for h in r["hits"])


@not_yet_skips
async def test_orders(store):
    orders = await store.orders(limit=2)
    if orders:
        await store.order(orders[0].id)


async def test_compare_week_list(monkeypatch):
    """Prices the 15-item week list in every store. Prints a table for a human check."""
    from handle_mcp import server
    from handle_mcp import stores as registry
    from tests.test_compare import WEEK_LIST

    monkeypatch.setattr(registry, "STORES", STORES)  # conftest swaps in fakes
    monkeypatch.setattr(app, "_instances", {})
    result = await server.compare_basket(WEEK_LIST)
    for name, quote in result["stores"].items():
        print(f"\n== {name} ==")
        if "error" in quote:
            print(quote["error"])
            continue
        for ln in quote["lines"]:
            prod = ln["product"]
            mark = "  " if ln["sure"] else "? "
            print(
                f"{mark}{ln['item']:<22} → {prod['name'][:38]:<38} {prod['size'] or '':<10}"
                f" {ln['line_total']:>7} kr. {ln['note'] or ''}"
            )
        for item in quote["missing"]:
            print(f"✗ {item:<22} → ikke fundet")
        print(
            f"varer={quote['products_total']} gebyrer={quote['fees']} total={quote['total']}"
            f" minimum nået={quote['minimum_met']} noter={quote['notes']}"
        )
    print(f"\n{result['summary']}")
    assert result["cheapest"]


# Captured 2026-11-11 (BilkaToGo's hakket oksekød 2026-12-01: the first one left the range):
# skyr, rugbrød and hakket oksekød (no label) at BilkaToGo; Cocio
# kakaomælk and flanksteak (no label) at nemlig; skyr, letmælk and oksekød (no label) at REMA. A product can leave the range: then its
# reason says "kender ikke varen", and the test says which one.
NUTRITION = {
    "bilkatogo": {"19753": True, "20824": True, "180520": False},
    "nemlig": {"5070417": True, "5027322": False, "5060880": False},
    "rema1000": {"20385": True, "20758": True, "400171": False},
}


@not_yet_skips
async def test_nutrition(store):
    if store.name not in NUTRITION:
        raise NotImplementedError
    expected = NUTRITION[store.name]
    answer = await store.nutrition(list(expected))
    for p in answer:
        n = p.nutrition
        print(f"\n[{store.name}] {p.id} {p.name}: {n or p.reason}")
        assert "kender ikke varen" not in (p.reason or ""), p.id
        assert (n is not None) is expected[p.id], p.id
        if n:
            assert n.per in ("100 g", "100 ml") and n.energy_kcal and n.protein and n.salt
