"""Netto: the cart is the shared Netto+ shopping list (docs/adr/0027).

The list lives in Firestore (project prod-customerprogram), one document per
line under p-env/tid4/shoppingLists/<id>/listItems. A line written here carries
the product's Algolia id, so it reads back as that product; free-text lines the
human wrote in the app are counted in a warning and never touched, except a
ticked-off line, which is bought and removed on the next write (as in REMA,
docs/adr/0007). Scan&Go, payment and the rest of Netto+ are never touched.
Writes are sequential with a short pause: a human pace, no polling.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from decimal import Decimal
from typing import Any

from handle_mcp.models import Cart, CartLine, QuantityResult
from handle_mcp.stores import StoreError
from handle_mcp.stores._http import request

FIRESTORE = (
    "https://firestore.googleapis.com/v1/projects/prod-customerprogram"
    "/databases/(default)/documents/p-env/tid4/shoppingLists"
)
PAUSE = 0.3  # seconds between writes
IS_LIST = (
    "Kurven er din delte indkøbsliste i Netto+ appen. Du handler selv i Netto og "
    "betaler selv. Priserne er Netto-appens standardbutik og kan afvige i din butik."
)


def _field(fields: dict, key: str) -> Any:
    value = fields.get(key) or {}
    for kind in ("stringValue", "booleanValue", "integerValue", "doubleValue"):
        if kind in value:
            return value[kind]
    return None


def _qty(fields: dict) -> int:
    try:
        return max(0, int(float(_field(fields, "qty") or 0) + 0.5))
    except (TypeError, ValueError):
        return 0


class NettoListMixin:
    """get_cart and set_quantities on the list. Needs auth.py and `_by_ids()`."""

    name: str
    _client: Any
    _write_lock: asyncio.Lock

    async def _items(self, list_id: str) -> list[dict]:
        docs: list[dict] = []
        token = None
        for _ in range(50):  # follow nextPageToken; 50 pages is far beyond a list
            params: dict[str, Any] = {"pageSize": 200}
            if token:
                params["pageToken"] = token
            resp = await request(
                self._client, "GET", f"{FIRESTORE}/{list_id}/listItems", "Netto", params=params
            )
            if resp.status_code != 200:
                raise StoreError(f"Netto-listen svarer {resp.status_code}. Prøv igen senere.")
            try:
                data = resp.json()
            except ValueError as exc:
                raise StoreError(
                    "Netto-listen svarer ikke med data. API'et kan have ændret sig."
                ) from exc
            docs += [
                d
                for d in data.get("documents") or []
                if isinstance(d, dict) and isinstance(d.get("fields"), dict)
            ]
            token = data.get("nextPageToken")
            if not token:
                break
        return docs

    async def _write_doc(
        self, method: str, url: str, body: dict | None = None, ok: tuple[int, ...] = ()
    ) -> None:
        resp = await request(self._client, method, url, "Netto", json=body)
        if resp.status_code not in (200, 201, *ok):
            raise StoreError(f"Netto afviste ændringen af listen ({resp.status_code}).")
        await asyncio.sleep(PAUSE)

    @staticmethod
    def _doc_id(doc: dict) -> str:
        return str(doc.get("name") or "").rsplit("/", 1)[-1]

    async def get_cart(self) -> Cart:
        list_id = await self.list_id()  # type: ignore[attr-defined]
        docs = await self._items(list_id)
        lines: dict[str, CartLine] = {}
        texts = 0
        for doc in docs:
            fields = doc["fields"]
            if _field(fields, "checked") is True:  # ticked off in the app: bought
                continue
            pid = _field(fields, "algoliaObjectId")
            if not isinstance(pid, str) or not pid:
                texts += 1
                continue
            name = str(_field(fields, "itemName") or "")
            line = lines.setdefault(pid, CartLine(pid, name, 0, Decimal(0)))
            line.quantity += _qty(fields)
        unpriced = 0
        if lines:  # one search prices the whole list
            prices = {p.id: p for p in await self._by_ids(list(lines))}  # type: ignore[attr-defined]
            for pid, line in lines.items():
                if product := prices.get(pid):
                    line.name = product.name or line.name
                    line.line_total = product.price * line.quantity
                else:  # no price in the index: 0.00 must not pass as free
                    unpriced += 1
        total = sum((line.line_total for line in lines.values()), Decimal(0))
        cart = Cart(self.name, list(lines.values()), total, {}, total, delivery_mode="pickup")
        cart.warnings.append(IS_LIST)
        if texts:
            cart.warnings.append(
                f"{texts} linje(r) på listen er tekst uden pris og er ikke med i summen."
            )
        if unpriced:
            cart.warnings.append(
                f"{unpriced} vare(r) på listen har ingen pris hos Netto og er ikke med i summen."
            )
        return cart

    async def set_quantities(self, items: dict[str, int]) -> list[QuantityResult]:
        """Absolute amounts on the list; 0 removes. Read back and compared.
        Never orders or pays. One bad product is reported on its own line and
        does not stop the rest, as in REMA."""
        failed: dict[str, str] = {}
        async with self._write_lock:
            applied = await self._apply(items, failed)
        out = []
        for pid, n in items.items():
            if pid in failed:
                out.append(QuantityResult(pid, n, applied.get(pid), False, failed[pid]))
                continue
            got = applied.get(pid, 0)
            ok = got == n
            out.append(
                QuantityResult(
                    pid, n, got, ok, None if ok else f"Listen har {got} i stedet for {n}."
                )
            )
        return out

    async def _resolve(self, want: dict[str, int]) -> dict[str, str]:
        """Receipt lines carry an EAN, the list needs the Algolia id: map the
        barcodes among the asked ids to product ids (identity for the rest)."""
        eans = [pid for pid in want if pid.isdigit() and len(pid) >= 8]
        if not eans:
            return {}
        try:
            found = await self._by_eans(eans)  # type: ignore[attr-defined]
        except StoreError:
            return {}
        return {p.ean: p.id for p in found if p.ean and p.ean in eans}

    async def _apply(self, want: dict[str, int], failed: dict[str, str]) -> dict[str, int]:
        resolved = await self._resolve(want)
        # Work in product ids; report back in the ids that were asked for.
        ask = {resolved.get(pid, pid): n for pid, n in want.items()}
        back = {resolved.get(pid, pid): pid for pid in want}
        list_id = await self.list_id()  # type: ignore[attr-defined]
        docs = await self._items(list_id)
        by_pid: dict[str, list[dict]] = {}
        for doc in docs:
            pid = _field(doc["fields"], "algoliaObjectId")
            if isinstance(pid, str) and pid:
                by_pid.setdefault(pid, []).append(doc)
        # Ticked off means bought: removed on this write, as in REMA (ADR 0007),
        # except a line brought back for a product asked for again.
        reused = {
            id(by_pid[pid][0])
            for pid, n in ask.items()
            if n
            and by_pid.get(pid)
            and all(_field(d["fields"], "checked") is True for d in by_pid[pid])
        }
        for doc in docs:
            if _field(doc["fields"], "checked") is True and id(doc) not in reused:
                try:
                    await self._delete(list_id, doc)
                except StoreError:
                    pass  # cleanup must not stop the changes asked for
        products = {}
        missing = [pid for pid, n in ask.items() if n and not by_pid.get(pid)]
        if missing:
            try:
                products = {p.id: p for p in await self._by_ids(missing)}  # type: ignore[attr-defined]
            except StoreError as exc:
                for pid in missing:
                    failed[back[pid]] = str(exc)
        for pid, n in ask.items():
            if back[pid] in failed:
                continue
            try:
                await self._reconcile(list_id, pid, n, by_pid.get(pid, []), products.get(pid))
            except StoreError as exc:  # one bad product: noted, the rest goes on
                failed[back[pid]] = str(exc)
        applied: dict[str, int] = {}
        for doc in await self._items(list_id):
            fields = doc["fields"]
            pid = _field(fields, "algoliaObjectId")
            if isinstance(pid, str) and pid and _field(fields, "checked") is not True:
                asked = back.get(pid, pid)
                applied[asked] = applied.get(asked, 0) + _qty(fields)
        return applied

    async def _delete(self, list_id: str, doc: dict) -> None:
        await self._write_doc("DELETE", f"{FIRESTORE}/{list_id}/listItems/{self._doc_id(doc)}")

    async def _reconcile(
        self, list_id: str, pid: str, n: int, docs: list[dict], product: Any
    ) -> None:
        active = [d for d in docs if _field(d["fields"], "checked") is not True]
        bought = [d for d in docs if _field(d["fields"], "checked") is True]
        if n == 0:
            for doc in active:
                await self._delete(list_id, doc)
            return
        if active:
            if _qty(active[0]["fields"]) != n:
                await self._patch(list_id, active[0], {"qty": {"doubleValue": n}})
            for doc in active[1:]:
                await self._delete(list_id, doc)
            return
        if bought:
            await self._patch(
                list_id,
                bought[0],
                {"qty": {"doubleValue": n}, "checked": {"booleanValue": False}},
            )
            return
        if product is None:
            raise StoreError(f"Netto kender ikke varen {pid}. Søg den frem først.")
        now = int(time.time() * 1000)
        item_id = str(uuid.uuid4())
        fields: dict[str, Any] = {
            "id": {"stringValue": item_id},
            "itemName": {"stringValue": product.name},
            "qty": {"doubleValue": n},
            "qtyUnit": {"stringValue": "stk"},
            "checked": {"booleanValue": False},
            "addedTs": {"integerValue": str(now)},
            "modifiedTs": {"integerValue": str(now)},
            "algoliaObjectId": {"stringValue": pid},
        }
        if product.ean:
            fields["ean"] = {"stringValue": product.ean}
        await self._write_doc(
            "POST",
            f"{FIRESTORE}/{list_id}/listItems?documentId={item_id}",
            {"fields": fields},
            ok=(409,),  # the create landed but its answer was lost: it is there
        )

    async def _patch(self, list_id: str, doc: dict, fields: dict) -> None:
        fields = dict(fields)
        fields["modifiedTs"] = {"integerValue": str(int(time.time() * 1000))}
        mask = "&".join(f"updateMask.fieldPaths={key}" for key in fields)
        await self._write_doc(
            "PATCH",
            f"{FIRESTORE}/{list_id}/listItems/{self._doc_id(doc)}?{mask}",
            {"fields": fields},
        )
