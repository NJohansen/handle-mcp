"""nemlig.com nutrition: the "Næringsindhold" table on the product page, from productbff.

GET productbff/api/web/productDetails/{id}: `product.detailDeclaration[]` has `tableHeader`
("Næringsindhold pr. 100 ml", "") and `tableItems` ([label, value] rows). Works with the
anonymous token (seen live 2026-11-11). One call per product, so search does not use it.
The same page says the country ("**Oprindelsesland:** Spanien" in `detailGeneral`) and the
barcode (`structuredData`, the schema.org Product's `gtin`, seen live 2026-12-18): search says
neither (ADR 0025). Shapes: tests/fixtures/nemlig/README.md.
"""

from __future__ import annotations

import re
from typing import Any

from handle_mcp import nutrition
from handle_mcp.models import ProductNutrition
from handle_mcp.stores import StoreError
from handle_mcp.stores._http import per_product
from handle_mcp.stores.nemlig.recipes import BFF

NO_LABEL = "nemlig viser ingen næringsdeklaration for varen (ofte frisk kød, frugt og grønt)."
UNKNOWN = "nemlig kender ikke varen."


def origin(general: Any) -> list[str] | None:
    """'**Oprindelsesland:** Spanien, Italien' in the page's facts."""
    found = re.search(r"\*\*Oprindelsesland:\*\*\s*([^\n]+)", str(general or ""))
    names = [n.strip(" *") for n in re.split(r",| og ", found[1])] if found else []
    return [n for n in names if n] or None


def ean(data: dict) -> str | None:
    """The page's schema.org gtin. Loose produce has nemlig's own number, padded with zeros
    ("00000000539616"): that is no barcode a pack carries."""
    graph = (data.get("structuredData") or {}).get("@graph") or []
    item = next((n for n in graph if isinstance(n, dict) and n.get("@type") == "Product"), {})
    code = str(item.get("gtin") or "")
    code = code[1:] if len(code) == 14 and code.startswith("0") else code
    real = code.isdigit() and len(code) in (8, 13) and not code.startswith(("0000", "2"))
    return code if real else None


def product_nutrition(product_id: str, data: dict) -> ProductNutrition:
    p = data["product"]
    label, per = None, None
    for block in p.get("detailDeclaration") or []:
        items = block.get("tableItems") or []
        rows = [(str(r[0] or ""), str(r[1] or "")) for r in items if len(r) >= 2]
        per = nutrition.basis(" ".join(str(h or "") for h in block.get("tableHeader") or []))
        if label := nutrition.label(rows, per):
            break
    return ProductNutrition(
        store="nemlig",
        id=str(p.get("id") or product_id),
        name=p.get("title") or None,
        nutrition=label,
        reason=None if label else NO_LABEL,
        origin=origin(p.get("detailGeneral")),
        ean=ean(data),
    )


class NutritionMixin:
    """nutrition() for NemligStore. Uses its `_public` (login optional)."""

    _public: Any

    async def nutrition(self, product_ids: list[str]) -> list[ProductNutrition]:
        if bad := [i for i in product_ids if not re.fullmatch(r"\d{1,12}", i)]:
            raise StoreError(
                f"Ukendt vare-id hos nemlig: {', '.join(bad)}. Brug id'et fra søgningen."
            )

        async def one(pid: str) -> ProductNutrition:
            data = await self._public("GET", f"{BFF}/productDetails/{pid}")  # 404: NotFound
            try:
                return product_nutrition(pid, data)
            except (KeyError, TypeError, AttributeError) as exc:
                raise StoreError("nemligs næringsindhold har ændret format.") from exc

        return await per_product("nemlig", product_ids, one, UNKNOWN)
