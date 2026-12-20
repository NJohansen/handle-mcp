# 0024: A product picture is the store's link, and only when asked

## The problem

An app that shows a shopping list wants the picture of the product that was picked. The
stores have one per product, but no answer carried it. A link per product also makes every
answer longer: a `compare_basket` with 30 lines in three stores and 5 candidates each would
carry 450 links that most callers never show.

## The decision

- `Product.image` holds the store's own link to the product's picture: nemlig `PrimaryImage`,
  BilkaToGo the first of `images`, REMA 1000 the `medium` size of the first of `images`.
  `null` when the store gives none. Only an `https://` link is kept.
- The link is in an answer only when the caller asks: `images: true` on `search_products` and
  `compare_basket`. Without it the key `image` is not there at all, so every answer is as
  long as before. No other tool has the argument.
- With `images: true`, `search_products` has `image` on every product (`null` when unknown),
  and `compare_basket` has it on the line's product and on each candidate that has one.
- The code fetches no picture, keeps none and changes no link. The caller shows the store's
  picture from the store's address.

## Why

Off by default keeps the promise of small answers (#213, #224) for callers that show text.
A link and no file keeps the server small, and the picture stays the store's: what the caller
shows is always the store's current picture, and the store sees who reads it.

## What it costs

A caller that shows the picture loads it from the store, so the store sees that request. A
link can stop working when the store moves its pictures: ask again, do not save it for long.
