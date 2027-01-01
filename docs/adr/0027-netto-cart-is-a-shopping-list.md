# 0027: Netto's cart is the Netto+ shopping list

## The problem

Netto is the fourth store. It has no home delivery and no webshop cart: Netto+
is Scan&Go and a digital shopping list in the physical store. The roadmap said
more stores when they offer home delivery; Netto does not, and pretending
otherwise would break compare_basket's fees and verdict.

## The decision

- Like REMA 1000 (ADR 0007), the cart is a shopping list: the human's shared
  Netto+ list. `get_cart` reads it, `set_cart_quantities` sets absolute amounts
  on it, 0 removes. The human shops in the store and pays there. Scan&Go and
  payment are never touched (ADR 0001).
- Login is the app's own flow: OAuth2 authorization code with PKCE on Salling
  Group's login page (`handle-mcp login netto --app`). The human types the
  password there, pastes the callback address back, and may paste a share link
  from the app (Indkøbsliste → Del) so the cart is their real list; without one,
  the backend's own list for the login is used. Only tokens are saved
  (ADR 0003). A refresh is one call, never retried blindly: the token rotates.
- Search and offers come from the app's public Algolia index
  (`prod_NETTO_PRODUCTS`, search-only key from the app). Prices are in øre under
  the app's default shopping-list store (7701), the price the app itself shows
  before a store is chosen; a Netto+ offer price (`cpOfferPrice`) wins over the
  shelf price, which becomes `before_price`. The cart and delivery info say the
  price can differ in the human's own Netto.
- The list lives in Firestore. A line written here carries the product's
  Algolia id; free-text lines the human wrote are counted in a warning and
  never touched. A ticked-off line is bought and removed on the next write,
  as in REMA.
- `terms` says no home delivery, `delivery_mode: "pickup"`, no fees, no
  minimum. Delivery slots, recipes and nutrition are
  `NotImplementedError`: the tools say so politely.
- Receipts are read only: `orders` is the digital receipt list
  (`GET api/cp/receipt`), `order` one receipt with its lines
  (`GET api/cp/receipt/details?receiptId=`). Refunds and hiding notifications
  are never touched. Receipt money is kroner, read from the app's own text so
  the øre survive.
- Calls are few, sequential and paced (a short pause between list writes, no
  polling), and every call carries handle-mcp's own User-Agent (ADR 0021). The
  app-identifying headers the backend requires are protocol, not a disguise.

## Why

- The list is the one place Netto lets a program write that the human sees and
  controls, and that cannot order or take money.
- A shared list the human chose is their list, not a second one to remember.
- Honest terms keep compare_basket fair: Netto's total is goods only, and the
  verdict already counts the trip for pickup stores.

## Proven live

On 30 December 2026, against a real Netto+ account: PKCE login, subscribe to
the human's shared list from their share link, a test line written, seen in the
app on the phone, deleted again, list read back empty. Search prices matched
the app (Egelykke minimælk 10,60 kr). The receipt list and one receipt's
lines read back with the same login. Few calls, no polling.

## Not proven live

Whether a line written here ticks off cleanly during Scan&Go shopping, and
whether the default store's prices match every Netto. Both are said in the
cart's warning rather than guessed.
