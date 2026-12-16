# 0022: nemlig: a recipe's packs count in the cart

A recipe put in the cart on nemlig.com keeps its products in the basket's `Recipes[].RecipeLineItems`, not in `Lines`. nemlig counts them in `TotalProductsPrice`, and `AddToBasket` sets the sum of the product's own line and the recipe's packs, the recipe's first (seen live 2026-12-16): with 1 red pepper in the recipe, 1 adds no line, 2 adds one, 0 takes it out of the recipe.

Before, `get_cart` showed only `Lines`, and `set_cart_quantities` said "satte antallet til 0, ikke 1" for a product the recipe held. A model took that for sold out and added a substitute: the human got both.

`get_cart` lists a recipe's products as lines with `recipe`, the recipe's title. `applied` is the sum nemlig set. The lines add up to `products_total` again, and a count the store set is never called a refusal.
