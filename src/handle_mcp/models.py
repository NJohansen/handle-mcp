"""The few shapes every store returns. Money is Decimal DKK, never float or øre."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

# Does this tool call ask for product pictures? Off unless the caller says `images`: a link per
# product makes every answer longer, and most callers show no picture (ADR 0024).
IMAGES: ContextVar[bool] = ContextVar("images", default=False)


@contextmanager
def pictures(wanted: bool) -> Iterator[None]:
    """Answers written inside carry `image` on a product when `wanted`."""
    token = IMAGES.set(wanted)
    try:
        yield
    finally:
        IMAGES.reset(token)


def picture(link: Any) -> str | None:
    """The store's link to a picture, or None for anything that is no https link."""
    return link if isinstance(link, str) and link.startswith("https://") else None


@dataclass
class Product:
    store: str
    id: str  # the store's own product id, used in the cart
    name: str
    price: Decimal
    brand: str | None = None
    size: str | None = None  # as the store writes it, e.g. "1 l" or "400 g"
    unit_price: Decimal | None = None  # price per unit below
    unit: str | None = None  # "kg", "l" or "stk"
    ean: str | None = None
    on_offer: bool = False
    offer_text: str | None = None
    before_price: Decimal | None = None  # the price without the offer, when the store says it
    offer_until: date | None = None  # last day of the offer, when the store says it
    available: bool = True
    category: str | None = None  # the store's category path, e.g. "Frugt & grønt > Bananer"
    campaign: str | None = None  # the store's offer list, e.g. "Priskup", "Skarp pris", "Gratis"
    max_per_order: int | None = None  # offer limit, e.g. 1 for a free gift
    price_over_limit: Decimal | None = None  # price per pack above the offer limit
    use_by: date | None = None  # the pack's last date, when the store says it (ADR 0020)
    # The store's own marks, as the store writes them: "Økologi", "Nøglehulsmærket" (ADR 0023)
    labels: list[str] = field(default_factory=list)
    # Country of origin as the store names it, ["Spanien"]; None: the store does not say (ADR 0025)
    origin: list[str] | None = None
    image: str | None = None  # the store's link to its picture; in an answer only when asked


@dataclass
class Recipe:
    store: str
    id: str
    name: str
    url: str  # the store's recipe page: ingredients and how to cook it
    time: str | None = None  # as the store writes it, e.g. "30 min"
    persons: int | None = None
    group: str | None = None  # the store's theme, e.g. "Mad i fad" in nemlig's "Ugens udvalgte"
    tags: list[str] = field(default_factory=list)  # the store's own, e.g. "Under 30 min"


@dataclass
class RecipeProduct:
    id: str  # the store's product id, for set_cart_quantities
    name: str
    price: Decimal  # per pack
    quantity: int  # packs to buy for the persons asked for
    size: str | None = None
    available: bool = True
    offer_text: str | None = None


@dataclass
class RecipeItem:
    """One ingredient and the product the store picks for it."""

    ingredient: str
    product: RecipeProduct
    have_at_home: bool = False  # the store assumes you have it (salt, oil): left out of the total
    alternatives: list[RecipeProduct] = field(default_factory=list)


@dataclass
class RecipeSection:
    """One part of the method, e.g. "Salat", with its steps in order."""

    title: str | None
    steps: list[str] = field(default_factory=list)


@dataclass
class RecipeDetails:
    store: str
    id: str
    name: str
    url: str
    persons: int | None  # None when the store writes the recipe for pieces, not persons
    min_persons: int | None = None
    max_persons: int | None = None
    time: str | None = None
    description: str | None = None  # the store's short intro to the dish
    image: str | None = None  # link to the store's photo of the dish
    ingredients: list[str] = field(default_factory=list)  # the recipe's text, e.g. "2 stk. rødløg"
    ingredients_persons: int | None = None  # the persons that text is written for, not `persons`
    method: list[RecipeSection] = field(default_factory=list)  # how to cook it
    tip: str | None = None
    items: list[RecipeItem] = field(default_factory=list)
    total: Decimal = Decimal(0)  # the items to buy, without have_at_home items
    missing: list[str] = field(default_factory=list)  # product ids the store does not sell here


@dataclass
class CartLine:
    product_id: str
    name: str
    quantity: int
    line_total: Decimal
    recipe: str | None = None  # the store's recipe the line came with (nemlig), else None


@dataclass
class Cart:
    store: str
    lines: list[CartLine]
    products_total: Decimal
    fees: dict[str, Decimal]  # e.g. {"levering": 39, "pakning": 39}
    total: Decimal
    minimum_order: Decimal | None = None
    minimum_met: bool | None = None
    delivery: str | None = None  # chosen delivery time as text, if any
    warnings: list[str] = field(default_factory=list)
    delivery_mode: str | None = None  # "home", "pickup" or None when unknown (docs/adr/0006)
    pickup_store: str | None = None  # the store's name when delivery_mode is "pickup"


@dataclass
class QuantityResult:
    product_id: str
    requested: int
    applied: int | None  # what the store actually set; None if unknown
    ok: bool
    message: str | None = None


@dataclass
class StoreTerms:
    store: str
    home_delivery: bool
    delivery_fee: Decimal | None = None
    other_fees: dict[str, Decimal] = field(default_factory=dict)
    minimum_order: Decimal | None = None
    source: str = "api"  # "api" or "config"
    delivery_mode: str | None = None  # "home", "pickup" or None when unknown (docs/adr/0006)
    pickup_store: str | None = None  # the store's name when delivery_mode is "pickup"
    unknown_fee: str | None = None  # a fee the store does not tell, in Danish ("pakkegebyret")


@dataclass
class DeliveryInfo:
    store: str
    chosen_start: datetime | None = None
    chosen_end: datetime | None = None
    edit_deadline: datetime | None = None
    next_available: date | None = None
    note: str | None = None
    delivery_mode: str | None = None  # "home", "pickup" or None when unknown (docs/adr/0006)
    pickup_store: str | None = None  # the store's name when delivery_mode is "pickup"


@dataclass
class DeliverySlot:
    """A delivery time the store offers. Read only: handle-mcp never chooses one."""

    store: str
    start: datetime
    end: datetime
    price: Decimal | None  # delivery fee for this slot, None when the store does not say
    available: bool = True
    kind: str | None = None  # the store's type of delivery, e.g. "Fleksibel" or "Personlig"
    note: str | None = None


@dataclass
class Order:
    store: str
    id: str
    status: str
    total: Decimal | None  # fees included; None when the store does not say
    placed_at: datetime | None = None
    delivery_start: datetime | None = None
    delivery_end: datetime | None = None
    lines: list[CartLine] = field(default_factory=list)  # empty in order lists


@dataclass
class Nutrition:
    """Per 100 g or 100 ml, as the label says. Values are strings, not money (docs/adr/0010):
    "0.13", "1017", "<0.5". None when the label leaves a line out."""

    per: str | None  # "100 g" or "100 ml"; None when the store does not say
    energy_kj: str | None = None
    energy_kcal: str | None = None
    fat: str | None = None
    saturated_fat: str | None = None
    carbohydrate: str | None = None
    sugar: str | None = None
    protein: str | None = None
    salt: str | None = None
    fibre: str | None = None


@dataclass
class ProductNutrition:
    store: str
    id: str
    name: str | None
    nutrition: Nutrition | None  # None: no declaration (fresh meat, fruit) or unknown product
    reason: str | None = None  # why nutrition is None, in Danish
    origin: list[str] | None = None  # nemlig: its search does not say (ADR 0025)
    ean: str | None = None  # nemlig: its search does not say
