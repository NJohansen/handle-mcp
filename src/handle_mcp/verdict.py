"""compare_basket's verdict: the cheapest store on the items every store has."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from handle_mcp.compare import BasketQuote


def verdict(quotes: dict[str, Any]) -> dict[str, Any]:
    """Compare stores on the items every store has, plus each store's known fees. A fee a
    store does not tell (REMA 1000's packing fee) is never called included."""
    ok = {n: q for n, q in quotes.items() if isinstance(q, BasketQuote)}
    failed = ", ".join(n for n in quotes if n not in ok)
    if len(ok) < 2:
        priced = (
            f"Kun {', '.join(ok)} kunne prise listen." if ok else "Ingen butik kunne prise listen."
        )
        return {"cheapest": None, "summary": priced + (f" Fejl: {failed}." if failed else "")}
    common = set.intersection(*({ln.item for ln in q.lines if not ln.guess} for q in ok.values()))
    if not common:
        return {"cheapest": None, "summary": "Ingen vare blev fundet i alle butikker. Tjek listen."}
    totals = {
        n: sum((ln.line_total for ln in q.lines if ln.item in common), Decimal(0))
        + sum(q.fees.values(), Decimal(0))
        for n, q in ok.items()
    }
    cheapest = min(totals, key=lambda n: totals[n])
    unknown = {n: q.unknown_fee for n, q in ok.items() if q.unknown_fee}
    fees = f"uden {unknown[cheapest]}" if cheapest in unknown else "inkl. gebyrer"
    summary = f"Billigst: {cheapest} ({totals[cheapest]} kr. {fees}"
    summary += f" for de {len(common)} varer, alle butikker har)."
    known = {n: t for n, t in totals.items() if n not in unknown}
    if cheapest in unknown and known:  # the next one whose fees are all known
        second = min(known, key=lambda n: known[n])
        summary += f" Billigst med kendte gebyrer: {second} ({known[second]} kr.)."
    if ok[cheapest].delivery_mode == "pickup":  # no delivery: the trip and unknown fees count
        summary += f" {cheapest} er afhentning: du henter selv varerne. Se noter."
    if any(q.missing for q in ok.values()) or any(
        not ln.sure for q in ok.values() for ln in q.lines
    ):
        summary += " Nogle varer mangler eller er usikre. Tjek dem."
    if failed:
        summary += f" Fejl: {failed}."
    result = {"cheapest": cheapest, "comparable_totals": totals, "summary": summary}
    return result | ({"fees_unknown": unknown} if unknown else {})
