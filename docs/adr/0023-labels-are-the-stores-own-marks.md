# 0023: Labels are the store's own marks

Date: 2026-11-29

## Context

A product had no marks. "Is it øko?" was answered by the word "øko" in the name or brand. That
misses products the store marks as organic without the word (fruit, vegetables), and it cannot
say lactose free, gluten free, keyhole, Danish or animal welfare at all.

All three stores send their marks with each product in the search answer (live 2026-11-26):

- nemlig: `Labels`, a list of texts ("Øko (dansk)", "Nøglehulsmærket", "Glutenfri").
- BilkaToGo: `attributes[].attributeName` ("Økomærket DK", "Laktosefri", "Dansk").
- REMA 1000: `labels[].name` ("Økologi", "Nøglehul", "Bedre dyrevelfærd 3").

## Decision

Every product has `labels`: the store's own marks, as the store writes them, in the store's
order. An empty list when the store sends none.

- No translation to shared names here. The stores do not agree on the words, and a mark we
  rename is a mark we can get wrong. The model reads Danish.
- No mark is removed. nemlig's "Discount" and "Prismatch" and REMA 1000's "Avisvare" are price
  marks, not offers: an offer is `on_offer` and `offer_text`, and the tool description says so.
- The `oeko` flag reads the mark first (a label that starts with "øko"), then the word in the
  name or brand, as before.
- `compare_basket` candidates carry `labels` when there are any.

## Consequences

- A product can be øko without the word in its name: more products get `oeko: true`.
- A store that renames a mark changes the text in the answer. Nothing in the server depends on
  a text, except the øko prefix.
- A filter on marks (shared names, one table per store) can be built on top without a change
  to this field.
