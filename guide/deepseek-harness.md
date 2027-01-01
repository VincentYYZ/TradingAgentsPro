# TradingAgents-AShare in DeepSeek Harness

DeepSeek Harness (`dsh`, Web port 3080) connects directly to the application's
read-only MCP tools. The MCP process calls the existing backend on
`127.0.0.1:8002`; it does not introduce a listening port, call the 8888 prompt
parser, or change the model selected in Harness.

## Configure

Use a Python 3.10+ environment with `mcp>=2,<3`, `httpx`, and `jsonschema`.
In Harness Web, add an MCP server under Settings, or add this entry to the
`cordis.patch.yml` of the `web` profile (normally `~/.dsh/profiles/web/`).
If `mcp-manager` already has an entry, merge the new server into `servers`:

```yaml
- id: mcp-manager
  config:
    servers:
      tradingagents_ashare:
        transport: stdio
        command: /absolute/path/to/python
        args:
          - /absolute/path/to/TradingAgents-AShare/scripts/tradingagents_mcp.py
        enabled: true
        toolCallTimeoutMs: 110000
```

Start a new conversation after the server connects. If the application uses a
different loopback port, add `--port` and its number to `args`. For read-only
account routes, optionally inject `TRADINGAGENTS_API_TOKEN` through the host's
credential store into the MCP server environment. Without an authorized token,
account endpoints continue to return HTTP 401/403. The Xu saved holdings tool
reads the existing application's local list, not the brokerage account.

## Ask naturally

- “哪些行业形成结构了？哪些只是存续？分顶部、底部，注明收盘日。”
- “查比亚迪的结构、DIF、纠错线，再对比它的 60 分钟和日线。”
- “从我的持仓里找最近 10 个交易日净跌超过 5%且新形成底部结构的汽车股。”
- “先看今天涨停池，再交叉检查其中电子行业个股的结构。”

Tools cover Xu market and reports summary, industry catalog and rotation, sector
and stock signals, periods, K-lines, holdings, favorites, volume pool, plus
stock search, hot stocks, limit-up, macro, forecast and supported authorized
account reads. The bridge only publishes its explicit query allowlist and gets
the parameters from the application's live OpenAPI. It does not expose
generic requests, cache refresh/clear, generation of reports, order placement,
or updating holdings. API row arrays are paged with `result_limit` and
`result_offset`; `truncation` identifies fields that were shortened.

Industry structures in `xu_sector_structures` refer to the equal-weight
industry index, not its members. The tool only labels formations or confirmations
that can be verified from the same-date overview; missing or ambiguous rows are
listed separately. Historical holdings screening is limited to cached completed
QFQ sessions. For holdings or industry queries, verify coverage and actual
data dates before claiming a match does or does not exist.
