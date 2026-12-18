"""The tools as an MCP client sees them: real JSON-RPC (initialize handshake) in-process.

The tool descriptions are prompts for the model. tests/snapshots/tools.json holds names,
descriptions, input schemas and annotations, so every change to them shows in the diff.
Update on purpose: HANDLE_UPDATE_SNAPSHOT=1 uv run pytest tests/test_protocol.py
"""

import inspect
import json
import os
from pathlib import Path

import pytest
from mcp import Client

from handle_mcp import server
from tests.conftest import LEAK
from tests.test_privacy import CALLS

SNAPSHOT = Path(__file__).parent / "snapshots" / "tools.json"


async def _client_tools() -> list[dict]:
    async with Client(server.mcp, mode="legacy") as client:
        tools = (await client.list_tools()).tools
    return [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools]


async def test_tool_surface_matches_the_snapshot():
    tools = sorted(await _client_tools(), key=lambda t: t["name"])
    for tool in tools:  # Python 3.13+ strips docstring indents itself; 3.12 does not
        tool["description"] = inspect.cleandoc(tool["description"])
    if os.environ.get("HANDLE_UPDATE_SNAPSHOT") == "1":
        SNAPSHOT.write_text(
            json.dumps(tools, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
        pytest.skip("snapshot written: check the diff")
    assert tools == json.loads(SNAPSHOT.read_text(encoding="utf-8")), (
        "A tool's name, description, arguments or annotations changed. If on purpose: "
        "HANDLE_UPDATE_SNAPSHOT=1 uv run pytest tests/test_protocol.py"
    )


async def test_every_argument_has_a_description():
    """The model fills arguments from the schema: an argument without a description is a guess."""
    for tool in await _client_tools():
        description = inspect.cleandoc(tool["description"])
        assert not any(line.startswith(" ") for line in description.splitlines()), tool["name"]
        for arg, schema in tool["inputSchema"]["properties"].items():
            assert schema.get("description"), f"{tool['name']}({arg}) has no description"


async def test_write_tools_are_marked_and_never_order_or_pay():
    writes = {}
    for tool in await _client_tools():
        if not tool["annotations"]["readOnlyHint"]:
            assert tool["annotations"]["destructiveHint"] is True, tool["name"]
            assert "Never orders or pays." in tool["description"], tool["name"]
            writes[tool["name"]] = tool["description"]
    assert set(writes) == {"set_cart_quantities", "add_recipe_to_cart"}
    assert "ASK THE HUMAN FIRST" in writes["add_recipe_to_cart"]  # it adds a whole recipe


@pytest.mark.parametrize(("tool", "args"), CALLS, ids=[c[0] for c in CALLS])
async def test_every_tool_answers_one_line_of_text_to_a_client_of_today(tool, args):
    """No indentation (issue 213), and no structured copy of the same answer next to it."""
    async with Client(server.mcp) as client:
        assert all(t.output_schema is None for t in (await client.list_tools()).tools)
        result = await client.call_tool(tool, args)
    assert not result.is_error, result.content
    text = "".join(c.text for c in result.content if c.type == "text")
    assert "\n" not in text and isinstance(json.loads(text), dict)
    assert result.structured_content is None


@pytest.mark.parametrize(("tool", "args"), CALLS, ids=[c[0] for c in CALLS])
async def test_every_tool_answers_json_without_personal_data(tool, args):
    async with Client(server.mcp, mode="legacy") as client:
        result = await client.call_tool(tool, args)
    assert not result.is_error, result.content
    text = "".join(c.text for c in result.content if c.type == "text")
    json.loads(text)  # the model gets JSON it can read
    for secret in LEAK.values():
        assert str(secret) not in text, (tool, secret)


@pytest.mark.parametrize(
    ("tool", "args", "text"),
    [
        ("get_cart", {"store": "nope"}, "Ukendt butik 'nope'. Kendte butikker: broken, fake."),
        (
            "set_cart_quantities",
            {"store": "fake", "items": {"1": 99}},
            "Antal skal være 0-50. Forkert for: 1.",
        ),
        (
            "set_cart_quantities",
            {"store": "fake", "items": {"1": "mange"}},
            "Antal skal være et helt tal",
        ),
        (
            "set_cart_quantities",
            {"store": "fake", "items": {"1": "2_0"}},  # int() reads 20
            "Antal skal være et helt tal",
        ),
        (
            "set_cart_quantities",
            {"store": "fake", "items": {"1": True}},  # int() reads 1
            "Antal skal være et helt tal",
        ),
        (
            "add_recipe_to_cart",
            {"store": "fake", "recipe": "r1", "skip": ["Pizza"]},
            "Opskriften har ikke 'Pizza'. Ingredienser: mælk.",
        ),
    ],
)
async def test_errors_reach_the_model_as_clear_text(tool, args, text):
    async with Client(server.mcp, mode="legacy") as client:
        result = await client.call_tool(tool, args)
    assert result.is_error
    assert text in "".join(c.text for c in result.content if c.type == "text")


@pytest.mark.parametrize("key", ['"2"', "'2'", " 2 ", ' "2" '])
async def test_a_quoted_product_id_reaches_the_store_clean(key):
    # Some clients send the id with its quotes; nemlig answers HTTP 400 to '"701013"'.
    async with Client(server.mcp, mode="legacy") as client:
        result = await client.call_tool("set_cart_quantities", {"store": "fake", "items": {key: 3}})
    assert not result.is_error, result.content
    answer = json.loads("".join(c.text for c in result.content if c.type == "text"))
    assert [(r["product_id"], r["applied"]) for r in answer["results"]] == [("2", 3)]


async def test_one_failing_store_is_an_answer_not_a_tool_error():
    async with Client(server.mcp, mode="legacy") as client:
        result = await client.call_tool("search_products", {"query": "mælk", "stores": ["broken"]})
    assert not result.is_error
    text = "".join(c.text for c in result.content if c.type == "text")
    assert json.loads(text) == {"broken": {"error": "broken: API'et svarer 500"}}


async def test_every_tool_is_called_above():
    assert {t["name"] for t in await _client_tools()} == {tool for tool, _ in CALLS}
