# 0020: The use-by date is a fact, not a filter

## The problem

nemlig sells packs close to their last date and writes it in the size text:
`400 g / Rose / Sidste anv. dato: 04-12-2026` or `Bedst før: 06-12-2026`. `compare_basket`
suggested such a pack for a meal a week later (issue #212). The date was there, but only
as part of a text nobody reads as a date.

## The decision

- `Product.use_by` holds the date (ISO), read from nemlig's size text. `null` when the store
  writes none. BilkaToGo and REMA 1000 are not read: no date has been seen there.
- Every product answer has it: `search_products`, `list_offers`, and the `compare_basket`
  product and candidates (left out when unknown, as every other fact there).
- The code does not drop the pack, move it down or mark the line unsure. It does not know the
  delivery day or the day of the meal. The caller does, and the tool description says to
  check the date against both.

## Why

A short date is a good buy for dinner tonight and a bad one for next week. A rule in the
code would be wrong for one of them. This is the same line as ADR 0017 and 0019: the code
gives facts, the caller picks.
