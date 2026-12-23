# 0025: Origin is the store's own word, and unknown is unknown

Date: 2026-12-21

## Context

Families have rules about where food comes from: "dansk kød", "ingen tomater fra X". A product
had no country. The three stores say it in different places (live 2026-12-18):

- BilkaToGo: `countryOfOrigin` in the search hit, a list of Danish names (["Spanien"], or three
  countries for a mix of minced meat). Empty on most packed goods.
- REMA 1000: the search hit's `info` text, "Oprindelsesland: Spanien" (also "Se varen": on the
  pack). Its `origin_country` is a code ("ES", "ØØ"); the text is what the shop shows.
- nemlig: not in search. Only on the product page (`productDetails/{id}`, one call per
  product): "**Oprindelsesland:** Irland" in `detailGeneral`. The same page has the barcode
  (`structuredData`, schema.org `gtin`), which nemlig's search does not.

## Decision

- `origin` on every product: the countries as the store names them, in Danish. `null` when the
  store does not say. No code is turned into a name and no country is guessed from a name.
- `null` is unknown, never "not from" a country. The tool descriptions say so.
- nemlig's origin and barcode come from `get_nutrition`, which reads the product page already.
  Search makes no extra call per product: the model asks for the few products it considers.
- nemlig's own number for loose produce, padded with zeros ("00000000539616"), and in-house
  codes (starting with 2) are not a barcode: `ean` stays `null`.
- `compare_basket` candidates carry `origin` when it is known.

## Consequences

- A rule about a country can be checked against the store's word, not a guess.
- A store's text can lag behind the pack (fruit changes country with the season). The answer
  is the store's word, nothing more.
- nemlig needs one more call per product for the country: only on request.
