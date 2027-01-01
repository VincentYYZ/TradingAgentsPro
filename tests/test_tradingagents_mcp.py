import asyncio
import json
from importlib.metadata import version
from types import SimpleNamespace

import httpx
import pytest

pytest.importorskip("mcp")
if version("mcp").split(".")[0] != "2":
    pytest.skip("MCP bridge requires MCP SDK 2.x", allow_module_level=True)

from scripts.tradingagents_mcp import MarketTools, sector_structures


def test_sector_formation_is_not_confirmation_stale_or_persistent():
    def row(name, date, advice, **fields):
        return {"industry": name, "asof": date, "advice": advice, "bottom_status": "70", **fields}

    formed = "底部结构70% 本期形成；DIF 反向转折即纠错"
    response = sector_structures({"rows": [
        row("A", "2026-12-30", formed),
        row("B", "2026-12-30", "底部结构70% 存续（2026-12-29 转折），非当日新结构"),
        row("C", "2026-12-29", formed),
        row("D", "2026-12-30", "底部结构70% 本期确认"),
        row("E", "2026-12-30", "顶底结构并存，复核形成时间及纠错状态", top_status="100"),
    ]}, "em", "formed", "any")
    assert [x["industry"] for x in response["matches"]] == ["A"]
    assert [x["industry"] for x in response["insufficient"]] == ["C"]
    assert {x["industry"] for x in response["event_not_verifiable"]} == {"E"}


def test_query_allowlist_validates_and_never_sends_mutations():
    requested = []

    def endpoint(req):
        requested.append((req.method, req.url.path))
        if req.url.path == "/openapi.json":
            return httpx.Response(200, json={"paths": {
                "/v1/xu/stock/{code}": {"get": {"parameters": [
                    {"name": "code", "in": "path", "required": True, "schema": {"type": "string"}},
                    {"name": "force", "in": "query", "schema": {"type": "boolean"}},
                ]}},
                "/v1/xu/portfolio/saved": {"get": {}, "post": {}},
                "/v1/xu/refresh-caches": {"post": {}},
            }})
        return httpx.Response(200, json={"asof": "2026-12-30", "items": [1, 2, 3, 4]})

    async def run():
        async with httpx.AsyncClient(base_url="http://127.0.0.1:8002",
                                     transport=httpx.MockTransport(endpoint)) as http:
            bridge = MarketTools(http)
            tools = {t.name: t for t in (await bridge.list_tools(None, None)).tools}
            assert set(tools) == {"xu_stock", "xu_saved_holdings"}
            for name, args in [
                ("refresh", {}), ("xu_stock", {"code": "000001", "force": True}),
                ("xu_stock", {"code": "../portfolio/saved"}), ("xu_saved_holdings", {"body": {"tokens": []}}),
            ]:
                result = await bridge.call_tool(None, SimpleNamespace(name=name, arguments=args))
                assert result.model_dump(by_alias=True)["isError"] is True
            result = await bridge.call_tool(None, SimpleNamespace(name="xu_stock", arguments={
                "code": "000001", "result_offset": 1, "result_limit": 2,
            }))
            data = json.loads(result.content[0].text)
            assert data["data"] == {"asof": "2026-12-30", "items": [2, 3]}
            assert data["truncation"] == [{"field": "$.items", "total": 4, "offset": 1, "returned": 2}]

    asyncio.run(run())
    assert requested == [("GET", "/openapi.json"), ("GET", "/v1/xu/stock/000001")]
