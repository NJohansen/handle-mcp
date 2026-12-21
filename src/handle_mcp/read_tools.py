"""The tools that read products, recipes, offers and nutrition, and compare a basket.
They register on app.mcp. Nothing here writes.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from handle_mcp import compare, recipe_lines, units
from handle_mcp.app import (
    CATEGORY_RESULTS,
    MAX_CATEGORY_RESULTS,
    MAX_ITEMS,
    MAX_OFFSET,
    MAX_RECIPES,
    MAX_RESULTS,
    READ,
    StoreName,
    StoreNames,
    _call,
    _each,
    _names,
    _out,
    _persons,
    _tool,
)
from handle_mcp.models import pictures
from handle_mcp.stores import OFFER_CATEGORIES
from handle_mcp.verdict import verdict

Images = Annotated[
    bool,
    Field(description="True adds `image` to each product: the store's link to its picture."),
]


@_tool(READ)
async def search_products(
    query: Annotated[str, Field(description='What to find, in Danish, e.g. "letmælk".')],
    stores: StoreNames = None,
    limit: Annotated[int, Field(description="Products per store, 1-25.")] = 10,
    sort: Annotated[
        Literal["relevance", "price", "unit_price"],
        Field(description='"unit_price" is per kg/l/stk.'),
    ] = "relevance",
    images: Images = False,
) -> dict:
    """Search products in one or more stores. Returns price, price per kg/l, offers and EAN when
    known, use_by: the pack's last date when the store writes one (nemlig only), and labels: the
    store's own marks as the store writes them, so names differ per store ("Nøglehul",
    "Nøglehulsmærket", "MSC-mærket", "Frost"). A label is never an offer. origin: the country
    as the store names it (["Spanien"]), from BilkaToGo and REMA 1000; null when the store does
    not say. null is unknown, never "not from" a country: nemlig's search never says, so ask
    get_nutrition for the products you consider. Stores rank by relevance and put cheap products
    far down: when the human asks for the cheapest, use sort="unit_price" (per kg/l/stk) or
    "price". For a whole shopping list, use compare_basket."""
    limit = max(1, min(limit, MAX_RESULTS))
    with pictures(images):
        return _out(await _each(_names(stores), lambda s: compare.search(s, query, limit, sort)))


@_tool(READ)
async def search_recipes(
    query: Annotated[str, Field(description='Words to search for, e.g. "kylling karry".')],
    stores: StoreNames = None,
    limit: Annotated[int, Field(description="Recipes per store, 1-25.")] = 5,
) -> dict:
    """Find the stores' own recipes, e.g. "kylling karry". Returns name and link.
    Use it when the human names a dish; to browse by tag or category, use list_recipes.
    Use get_recipe for time, persons and the products to buy.
    nemlig and REMA 1000: BilkaToGo has no recipe search, use list_recipes with `category`
    there."""
    limit = max(1, min(limit, MAX_RESULTS))
    return _out(await _each(_names(stores), lambda s: s.recipes(query, limit)))


@_tool(READ)
async def get_recipe(
    store: StoreName,
    recipe: Annotated[
        str, Field(description="The recipe's link or id from search_recipes or list_recipes.")
    ],
    persons: Annotated[
        int | None, Field(description="People to cook for, 2-12. Leave out for the recipe's own.")
    ] = None,
) -> dict:
    """The products to buy for one of the store's recipes, as on its "Se varer og læg i kurv":
    per ingredient the store's product, packs for `persons` and alternatives. `have_at_home`
    items (salt, oil) are what the store assumes you have: left out of `total`, ask first.
    Also `image`, `description`, `method`, `tip`. Scale `ingredients` from `ingredients_persons`.
    `recipe` is the recipe's link or id from search_recipes or list_recipes. Put the products
    in the cart with add_recipe_to_cart after the human says yes.
    BilkaToGo: one pack per product, no alternatives; `persons` is fixed (null for pieces).
    REMA 1000: no login needed; packs for the recipe's own persons, `persons` is not used; no
    alternatives; an ingredient REMA has no product for is in `ingredients` only.
    `missing`: product ids not sold at the address: say so to the human."""
    return _out(await _call(store, "recipe", recipe, _persons(persons)))


@_tool(READ)
async def list_recipes(
    stores: StoreNames = None,
    tags: Annotated[
        list[str] | None, Field(description='Every tag must match, e.g. ["Familievenlig"].')
    ] = None,
    category: Annotated[
        str | None,
        Field(
            description='e.g. "aftensmad", "frokost", "juleopskrifter/julefrokost" or "madplan" '
            "(the store's week plans). Leave out for the default."
        ),
    ] = None,
    limit: Annotated[
        int,
        Field(
            description=f"Recipes per store, 1-{MAX_RECIPES}; with `ingredients` or `without` "
            f"1-{MAX_RESULTS}, a higher one is cut to {MAX_RESULTS}."
        ),
    ] = 20,
    offset: Annotated[
        int | None,
        Field(description="Skip this many recipes per store, to read the next page (default 0)."),
    ] = None,
    ingredients: Annotated[
        bool,
        Field(
            description="true: each recipe comes with its ingredient lines. With it, at most "
            f"{MAX_RESULTS} recipes per call."
        ),
    ] = False,
    without: Annotated[
        list[str] | None,
        Field(
            description='Words the household does not eat, e.g. ["oregano", "fisk"]: each '
            "recipe gets `hits`, its name and ingredient lines that hold one. Removes nothing."
        ),
    ] = None,
) -> dict:
    """Browse the store's recipes, with link, when the human has no dish in mind (for a dish by
    name, use search_recipes). No tags or category: this week's featured
    recipes (nemlig: "Ugens udvalgte"). With `tags`: recipes that have every tag, e.g.
    ["Familievenlig", "Budgetvenlig"] or ["Under 30 min", "Kylling"]. nemlig's tags include
    Under 20/30 min, Budgetvenlig, Familievenlig, Populær, Mad til flere dage, Vegetarisk,
    Kylling, Fisk, Oksekød, Gris and cuisines; an unknown tag answers with the full list.
    `category` (nemlig: aftensmad by default, frokost, madpakke, morgenmad, ...; a
    sub-category by name or with its parent, e.g. "julefrokost" or
    "juleopskrifter/julefrokost"; an unknown one answers with nemlig's list).
    To read every recipe in a tag or category: ask again with `offset` raised by `limit`, the
    same `limit` each time, until a store gives fewer than `limit`.
    To pick by what is in the dish (what the household does not eat, what is in the fridge, few
    ingredients): `ingredients` true gives each recipe its ingredient lines, as the store
    wrote them (null with `ingredients_reason` when the store did not give them). You judge:
    salmon is fish; a dish with one unwanted line ("1 tsk oregano") can often be cooked
    without it. Offer that to the human as "fits if we leave out ..."; after a yes,
    add_recipe_to_cart has `skip` and `swap`. `without` is a safety net for that: it removes
    nothing, and gives each recipe `hits`, its name and the lines that hold one of the words
    (inside longer words too: "løg" also hits "hvidløg"); `hits` null = the lines were not
    read, so nothing was checked. No store has such a filter itself.
    `category` "madplan" is the store's own week plans, the week in `group`: nemlig's "Ugens
    madplan", earlier weeks and "Mad til flere dage" (dinners and lunch boxes in one pack; no
    tags with it); BilkaToGo's plan for this week and the weeks before, 7 dinners each; REMA
    1000 has no week plan and answers with its "Avisopskrifter".
    BilkaToGo: no tags; no category is this week's "Madplan" (7 dinners); `category` is a path
    like aftensmad or aftensmad/pastaretter, an unknown one answers with the list.
    REMA 1000: no tags or category is "Avisopskrifter" (dinners from this week's leaflet);
    tags are REMA's own, e.g. Aftensmad, Mad for børn, Nem hverdagsmad, Kødfri, Fisk & skaldyr,
    and `category` is one more tag; an unknown tag answers with the list.
    Each recipe has the store's own `tags` (BilkaToGo has none), and `time` and `persons` when
    the store's list says them (REMA 1000; else null: get_recipe has them).
    Use get_recipe."""
    words = [w for w in without or [] if w.strip()]
    lines = ingredients or bool(words)
    limit = max(1, min(limit, MAX_RESULTS if lines else MAX_RECIPES))
    offset = max(0, offset or 0)

    async def page(store: Any) -> Any:
        if not tags and not category:
            found = (await store.featured_recipes(offset + limit))[offset:]
        else:
            found = await store.recipes_by_tag(tags or [], category, limit, offset)
        return await recipe_lines.with_ingredients(store, found, words) if lines else found

    return _out(await _each(_names(stores), page))


@_tool(READ)
async def list_offers(
    stores: StoreNames = None,
    limit: Annotated[
        int | None,
        Field(
            description="Without `category`: products per offer list, 1-25 (default 25). "
            "With it: products per store, 1-60 (default 60)."
        ),
    ] = None,
    category: Annotated[
        str | None,
        Field(description="One category: " + ", ".join(f'"{c}"' for c in OFFER_CATEGORIES) + "."),
    ] = None,
    offset: Annotated[
        int | None,
        Field(
            description="With `category`: skip this many products per store, to read the next "
            f"page (default 0, up to {MAX_OFFSET})."
        ),
    ] = None,
) -> dict:
    """List this week's offers in each store, also items you would not search for. For one
    named product, use search_products.
    Without `category`, a first look only: nemlig's Skarp pris, Priskup, Dagstilbud, Undgå
    madspild and gifts; the first of BilkaToGo's offers; REMA 1000's leaflet (Avisvarer). For a
    meal plan or a shopping list, call once per `category` you buy from: every offer in it, in
    each store. A category can hold more than `limit` offers: ask again with `offset` raised
    by `limit` until a store gives fewer than `limit`. A `limit` over 60 is read as 60.
    Each product has price, before_price and offer_until (null when the store does not say),
    offer_text (multi-buy, max per customer) and campaign (the store's name for the offer). A
    product on two lists is shown once. A list the store fails to send is left out (see the
    server log). Free gifts have price 0, max_per_order and their own product id, and are not
    cut by `limit`. use_by is the pack's last date (nemlig only, else null)."""
    if offset and category is None:
        raise ToolError("offset kræver en category.")
    offset = offset or 0
    if not 0 <= offset <= MAX_OFFSET:  # a silent cut would give the page at 900 again, forever
        raise ToolError(f"offset skal være 0-{MAX_OFFSET}. Længere ind kan tilbuddene ikke læses.")
    if category is not None:
        category = category.strip().lower()
        if category not in OFFER_CATEGORIES:
            known = ", ".join(OFFER_CATEGORIES)
            raise ToolError(f"Ukendt kategori '{category}'. Vælg en af: {known}.")
        limit = max(1, min(limit or CATEGORY_RESULTS, MAX_CATEGORY_RESULTS))
    else:
        limit = max(1, min(limit or MAX_RESULTS, MAX_RESULTS))
    return _out(await _each(_names(stores), lambda s: s.offers(limit, category, offset)))


@_tool(READ)
async def get_nutrition(
    store: StoreName,
    product_ids: Annotated[
        list[str], Field(description="Product ids from the same store, up to 50.")
    ],
) -> dict:
    """Nutrition per 100 g or 100 ml from the store's label: energy_kj, energy_kcal, fat,
    saturated_fat, carbohydrate, sugar, protein, salt, fibre as strings ("0.13", "<0.5"), null
    when the label leaves a line out. No label (often fresh meat, fruit): `nutrition` null with a
    `reason`. nemlig also gives origin (the country, as the store names it) and ean, which its
    search does not: null when the page does not say. Up to 50 ids from search_products,
    list_offers or compare_basket; duplicates are removed. nemlig, BilkaToGo and REMA 1000; no
    login needed."""
    ids = list(dict.fromkeys(i.strip() for i in product_ids if i.strip()))  # order kept
    if not ids or len(ids) > MAX_ITEMS:
        raise ToolError(
            "Ingen vare-id'er angivet." if not ids else f"Højst {MAX_ITEMS} varer pr. kald."
        )
    return _out({"products": await _call(store, "nutrition", ids)})


@_tool(READ)
async def compare_basket(
    items: Annotated[
        list[str], Field(description='One line per item with the amount, e.g. "rugbrød 1 kg".')
    ],
    stores: StoreNames = None,
    images: Images = False,
) -> dict:
    """Price a shopping list in each store, e.g. ["2 x letmælk 1 l", "rugbrød", "æg 10 stk"].
    Write the amount you need ("fior di latte 300 g"), not a pack size. Units: g, kg, ml, cl, dl,
    l, stk, ruller, or a count first ("2 x"). "2 dåser", "1 flaske" or "1 bundt" is read as that
    many packs and "item_notes" says so: write a weight or volume when you know it. Returns per
    item a suggested product and up to 5 "candidates" (the suggestion first, one øko when found) with
    the cost for the amount and flags: name_match, size_fits, prepared (cold cuts, smoked,
    breaded), processed (frost/konserves), blend, oeko, labels (the store's own marks, e.g.
    "Laktosefri"), origin (the country, when the store says it). The suggestion is a guess by
    word rules: pick the candidate that fits the user. "sure" false: the code could not tell, so
    read the names and pick; ask the human when you cannot tell either or none fits
    (search_products finds more). "use_by" is the pack's last date (nemlig only): check it
    against the delivery day and the day of the meal. Unknown facts and false flags are left
    out. Also total incl. fees and minimum order met. Only reads: use set_cart_quantities with
    the chosen ids after."""
    items = [i.strip() for i in items if i.strip()]
    if not items:
        raise ToolError("Indkøbslisten er tom.")
    if len(items) > MAX_ITEMS:
        raise ToolError(f"Højst {MAX_ITEMS} varer pr. liste.")
    with pictures(images):  # the candidates are written while the stores are read
        quotes = await _each(_names(stores), lambda s: compare.quote(s, items))
        hints = units.notes(items)  # once, not per store: "2 dåser" was read as 2 packs
        answer = _out(
            {"stores": quotes, **verdict(quotes), **({"item_notes": hints} if hints else {})}
        )
    for quote in answer["stores"].values():  # "Unknown facts are left out": 8 nulls per line
        for line in quote.get("lines", []):
            if line.get("product"):
                line["product"] = {k: v for k, v in line["product"].items() if v is not None}
    return answer
