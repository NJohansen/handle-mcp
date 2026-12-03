"""nemlig.com delivery: the chosen time and the time picker's list. Read only: the human
chooses the time on nemlig.com (docs/adr/0001)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from handle_mcp.models import DeliveryInfo, DeliverySlot

log = logging.getLogger(__name__)

WEB = "https://www.nemlig.com/webapi"
DK = ZoneInfo("Europe/Copenhagen")
SLOT_KINDS = {0: "Personlig", 1: "Fleksibel"}  # Type: attended / unattended delivery


def _money(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _time(value: str | None) -> datetime | None:
    """An ISO time, or None. nemlig sometimes sends text: OrderDate "03/11-2026 kl. 14-21"."""
    if not value or value.startswith(("0001-", "9999-")):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        log.debug("nemlig: ikke en tid: %r", value)
        return None


def _now() -> datetime:
    return datetime.now(DK)


def _basket_slot(value: str | None) -> tuple[datetime | None, datetime | None]:
    """The basket's TimeslotUtc, "2026120514-120-900": start hour in UTC, then minutes.
    Read live 2026-12-03: "2026120514-120-900" is 15-17 and "2026120513-420-840" is 14-21."""
    try:
        hour, minutes, _rest = (value or "").split("-", 2)
        start = datetime.strptime(hour, "%Y%m%d%H").replace(tzinfo=UTC)
        return start, start + timedelta(minutes=int(minutes))
    except ValueError:
        return None, None


def _dk(value: datetime | None) -> datetime | None:
    """nemlig sometimes sends a time without a zone: it is Danish time."""
    return value.replace(tzinfo=value.tzinfo or DK) if value else None


def _open_slot(basket: dict) -> tuple[datetime | None, datetime | None]:
    """The basket's slot, or none when it has ended (the last order's slot stays there)."""
    start, end = _basket_slot(basket.get("TimeslotUtc"))
    return (None, None) if end and end < _now() else (start, end)


class DeliveryMixin:
    """Needs `name`, `_basket()` and `_api()` from NemligStore."""

    async def delivery_info(self) -> DeliveryInfo:
        """The time in the basket. nemlig always puts one there, its own guess or the human's
        choice, and no field tells which (#211). So the note never says "chosen"."""
        basket = await self._basket()
        start, end = _open_slot(basket)
        deadline = None
        if start:  # DeliverySpot is the last order: its deadline counts only for the same slot
            spot = await self._api("GET", f"{WEB}/Order/DeliverySpot") or {}
            if _dk(_time((spot.get("TimeSlot") or {}).get("Start"))) == start:
                deadline = _time(spot.get("EditDeadline"))
        text = basket.get("FormattedDeliveryTime") if start else None
        return DeliveryInfo(
            store=self.name,
            delivery_mode="home",
            chosen_start=start,
            chosen_end=end,
            edit_deadline=deadline,
            note=(
                f"Tid i kurven: {text}. Tjek på nemlig.com, at det er den tid, du vil have. "
                "Gebyret afhænger af tiden (ca. 19-51 kr.)."
                if text
                else "Ingen tid i kurven. Gebyret afhænger af tiden (ca. 19-51 kr.). Vælg på nemlig.com."
            ),
        )

    async def delivery_slots(self, days: int = 7) -> list[DeliverySlot]:
        """The time picker's list (GET). Logged in, so prices are for our zone. Never choose a
        slot here: the human does (docs/adr/0001)."""
        slots: list[DeliverySlot] = []
        start, seen = None, 0
        for _page in range(days):  # every page has at least one day, so this is the cap
            params = {"days": days - seen, "showForSubscriptions": "false", "startDate": start}
            url = f"{WEB}/v2/Delivery/GetDeliveryDays"
            data = await self._api("GET", url, params={k: v for k, v in params.items() if v})
            day_list = (data or {}).get("DayRangeHours") or []
            for day in day_list:
                slots += [self._slot(h) for h in day.get("DayHours") or []]
            seen, start = seen + len(day_list), (data or {}).get("NextRangeStart")
            if not day_list or not start or seen >= days:
                break
        return [s for s in slots if s]

    def _slot(self, hour: dict) -> DeliverySlot | None:
        day, deadline = _time(hour.get("Date")), _time(hour.get("Deadline"))
        if day is None or None in (hour.get("StartHour"), hour.get("EndHour")):
            return None
        return DeliverySlot(
            store=self.name,
            start=day.replace(tzinfo=DK) + timedelta(hours=hour["StartHour"]),
            end=day.replace(tzinfo=DK) + timedelta(hours=hour["EndHour"]),
            price=_money(hour.get("DeliveryPrice")),
            available=hour.get("Availability") == 0,  # 1 past deadline, 2 sold out, 3 off
            kind=SLOT_KINDS.get(hour.get("Type")),
            note=f"Bestil senest {deadline:%d/%m kl. %H:%M}" if deadline else None,
        )
