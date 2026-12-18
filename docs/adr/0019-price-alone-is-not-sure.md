# 0019: The price alone is not sure

Seen live: "dild" gave a dill snaps, "hvidløg" a naan bread and "kikærter" a fusilli, each with `sure: true`. Every one of them has the word in its name, so the name fits fully, and the lowest price per kg or litre came first.

A line with no weight or volume is not marked sure when more than one product fits its name equally well. The line's `note` says how many fit and that the price chose. The order of the candidates does not change.

No word rule decides which product is the right one ("af", "snaps", a comma). That list has no end. The code says what it knows: it chose on price. The caller reads the names and picks.

A line with an amount ("mælk 1 l") stays as before: the amount is a second fact to choose on.
