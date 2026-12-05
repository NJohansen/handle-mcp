"""Pack words on a list line: '2 dåser' is 2 packs, never a search word (issue #215)."""

import pytest

from handle_mcp import compare, server
from handle_mcp import stores as registry
from handle_mcp.match import parse_item
from handle_mcp.units import notes, plain
from tests.test_compare import Bilka, Nemlig


@pytest.mark.parametrize(
    ("item", "clean"),
    [
        ("kikærter 2 dåser", "2 x kikærter"),
        ("2 dåser kikærter", "2 x kikærter"),
        ("kokosmælk 2 dåser 400 ml", "2 x kokosmælk 400 ml"),
        ("ahornsirup 1 flaske", "ahornsirup"),
        ("dild 1 bundt", "dild"),
        ("kaffe 2 pk.", "2 x kaffe"),
        ("2 x tomater 1 dåse", "2 x tomater"),
        ("2 x tomater 3 dåser", "6 x tomater"),
        ("ost 1 pakke 200 g", "ost 200 g"),  # the weight stays for the matcher
        ("persille 1/2 bundt", "persille"),  # part of a pack is a whole pack
        ("persille ½ bundt", "persille"),
        ("kokosmælk 1½ dåse", "2 x kokosmælk"),
        ("fløde 1 1/2 karton", "2 x fløde"),
        ("tomater 1,5 dåse", "2 x tomater"),
        ("kikærter 2-3 dåser", "3 x kikærter"),  # a range takes the most
        ("kikærter 2 – 3 dåser", "3 x kikærter"),
    ],
)
def test_a_pack_word_is_a_count_of_packs(item, clean):
    assert plain(item)[0] == clean
    assert "ikke en enhed" in plain(item)[1]


def test_the_note_names_the_line_the_word_and_the_count():
    note = plain("kikærter 2 dåser")[1]
    assert note.startswith("'kikærter 2 dåser': 'dåser' er ikke en enhed")
    assert "regnet som 2 pakker" in note and "2 x kikærter 400 g" in note
    assert "regnet som 1 pakke." in plain("dild 1 bundt")[1]


@pytest.mark.parametrize("item", ["hvidløg 2 fed", "oregano 1 tsk.", "olie 2 spsk"])
def test_a_kitchen_measure_is_one_pack(item):
    clean, note = plain(item)
    assert parse_item(clean)[0] == 1 and len(parse_item(clean)[1]) == 1
    assert "mindre end en pakke" in note


@pytest.mark.parametrize(
    "item",
    [
        "7 up",
        "3 kornsbrød",
        "2 x letmælk 1 l",
        "æg 10 stk",
        "glasnudler 200 g",
        "net appelsiner",
        "mælk 1,5 l",
        "toiletpapir 8 ruller",
        "2 dåser",  # nothing left to search for
        "tomater 1/0 dåse",  # not an amount
        "tomater 0 dåser",  # no packs: the human wrote it, the note cannot guess
    ],
)
def test_other_lines_are_left_alone(item):
    assert plain(item) == (item, None)


def test_notes_only_for_lines_with_a_pack_word():
    assert len(notes(["mælk 1 l", "kikærter 2 dåser", "rugbrød", "dild 1 bundt"])) == 2
    assert notes(["mælk 1 l"]) == []


async def test_compare_searches_without_the_pack_word(monkeypatch):
    """The store never sees 'dåser'; the answer keeps the caller's own line and says it once."""
    monkeypatch.setattr(registry, "STORES", {"nemlig": Nemlig, "bilkatogo": Bilka})
    store = server._store("bilkatogo")
    result = await server.compare_basket(["letmælk 2 flasker", "rugbrød"])
    assert store.searches == ["letmælk", "rugbrød"]
    line = result["stores"]["bilkatogo"]["lines"][0]
    assert line["item"] == "letmælk 2 flasker" and line["quantity"] == 2
    assert len(result["item_notes"]) == 1 and "'flasker'" in result["item_notes"][0]


async def test_a_counted_line_never_says_no_amount(monkeypatch):
    """'dild 1 bundt' has its count: only item_notes asks for a weight. 'rugbrød' has none."""
    monkeypatch.setattr(registry, "STORES", {"nemlig": Nemlig, "bilkatogo": Bilka})
    result = await server.compare_basket(["rugbrød 1 pakke", "bananer"])
    counted, plain_line = result["stores"]["bilkatogo"]["lines"]
    texts = [counted.get("note") or "", *(c.get("note") or "" for c in counted["candidates"])]
    assert not any("Ingen mængde" in t for t in texts)
    assert "Ingen mængde på listen" in plain_line["note"]


async def test_no_pack_word_no_item_notes(monkeypatch):
    monkeypatch.setattr(registry, "STORES", {"nemlig": Nemlig, "bilkatogo": Bilka})
    assert "item_notes" not in await server.compare_basket(["rugbrød"])


@pytest.mark.parametrize("what", ["pr. kg, l eller stk", "2 pakker"])
def test_the_no_amount_hint_and_its_strip_are_one_text(what):
    """Both are built from compare.NO_AMOUNT: a new wording cannot bring the hint back."""
    hint = compare.NO_AMOUNT.format(what=what)
    assert compare._counted(f"Usikkert match. Tjek varen. {hint} Tilbud 3 for 48 kr.") == (
        "Usikkert match. Tjek varen. Tilbud 3 for 48 kr."
    )
    assert compare._counted(hint) is None
