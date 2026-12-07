"""Every store call says who it is (ADR 0021)."""

from __future__ import annotations

import re

import httpx

from handle_mcp.stores._http import USER_AGENT, request
from handle_mcp.stores.rema1000.auth import HEADERS


def test_the_name_says_handle_mcp_and_where_to_write() -> None:
    assert re.fullmatch(
        r"Mozilla/5\.0 \(compatible; handle-mcp/[^;]+; \+https://handlemcp\.dk\)", USER_AGENT
    )


async def test_request_sets_the_name_and_keeps_the_caller_headers() -> None:
    seen: list[httpx.Headers] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.headers)
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await request(client, "GET", "https://store.example/a", "butik")
        await request(
            client, "GET", "https://store.example/b", "butik", headers={"X-Device": "web"}
        )

    assert [h["user-agent"] for h in seen] == [USER_AGENT, USER_AGENT]
    assert seen[1]["x-device"] == "web"


def test_rema_calls_outside_request_carry_the_name() -> None:
    assert HEADERS["User-Agent"] == USER_AGENT
