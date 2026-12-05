"""Pack words on a shopping-list line: "kikærter 2 dåser", "dild 1 bundt", "hvidløg 2 fed".

The matcher knows weights, volumes, pieces and rolls (match.UNITS). A recipe and a human also
write "2 dåser" or "1 flaske". Left alone, that word goes to the store's search and finds
"Lime Daiquiri (dåse)" for chickpeas. So before the matcher reads the line:

- A pack word with a number is a count of packs: "kikærter 2 dåser" is "2 x kikærter".
- Part of a pack is a whole pack ("1/2 bundt", "½ dåse"); a range takes the most ("2-3 dåser" is 3).
- A kitchen measure smaller than a pack ("2 fed", "1 tsk") is one pack.
- The word leaves the search. A note says what was done and how to write the amount.

Only the words listed here: "7 up" and "3 kornsbrød" stay as they are.
"""

from __future__ import annotations

import math
import re

from handle_mcp.match import AMOUNT, QTY_RE, read_amount

# One pack each. Singular and plural, and the short forms recipes use.
PACKS = (
    "dåser", "dåse", "ds", "flasker", "flaske", "fl", "bundter", "bundt", "bdt", "poser", "pose",
    "ps", "pakker", "pakke", "pk", "pkt", "glas", "bakker", "bakke", "bk", "kartoner", "karton",
    "bægre", "bæger", "tuber", "tube", "breve", "brev", "spande", "spand", "net", "potter",
    "potte",
)  # fmt: skip

# Less than a pack: buy one.
MEASURES = (
    "fed", "tsk", "spsk", "knsp", "nip", "håndfulde", "håndfuld", "kviste", "kvist", "stilke",
    "stilk", "drys",
)  # fmt: skip

# The number before the word: a range ("2-3"), else an amount as the matcher reads it ("1/2", "1½").
_WORD_RE = re.compile(
    rf"(?<![\w,./\-–])(?:(\d+)\s*[-–]\s*(\d+)|({AMOUNT}))\s*("
    + "|".join(PACKS + MEASURES)
    + r")\b\.?",
    re.IGNORECASE,
)

UNITS_HELP = "Skriv mængden som antal, vægt eller rumfang: '2 x kikærter 400 g', 'mælk 1 l'."


def plain(item: str) -> tuple[str, str | None]:
    """'kikærter 2 dåser' → ('2 x kikærter', note). A line with no pack word comes back as it
    is, with no note."""
    found = _WORD_RE.search(item)
    if not found:
        return item, None
    _low, high, single, word = found.groups()
    word = word.lower()
    value = read_amount(single) if single else None
    if not high and not value:
        return item, None  # "1/0 dåse": not an amount
    number = int(high) if high else math.ceil(value)  # "2-3 dåser" is 3, "1/2 bundt" is 1
    rest = " ".join((item[: found.start()] + " " + item[found.end() :]).split())
    count = 1
    if lead := QTY_RE.match(rest):  # '2 x tomater 1 dåse' already has its count
        count, rest = int(lead.group(1)), rest[lead.end() :]
    if not rest.strip():
        return item, None  # only "2 dåser": nothing left to search for
    if word in MEASURES:
        note = f"'{item}': '{word}' er mindre end en pakke, så det er regnet som 1 pakke."
    else:
        count *= max(number, 1)
        what = "1 pakke" if count == 1 else f"{count} pakker"
        note = f"'{item}': '{word}' er ikke en enhed, så det er regnet som {what}."
    clean = f"{count} x {rest}" if count > 1 else rest
    return clean, f"{note} {UNITS_HELP}"


def notes(items: list[str]) -> list[str]:
    """One note per line that had a pack word, in list order."""
    return [note for item in items if (note := plain(item)[1])]
