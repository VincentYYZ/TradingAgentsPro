# -*- coding: utf-8 -*-
"""A 股直连数据源（xu-agent / a-stock-data 风格）：腾讯 K线 + 实时行情，零鉴权、不依赖 akshare。

- get_stock_data：腾讯 K 线（日线），返回与其它 provider 一致的 CSV 文本
- get_indicators：腾讯 K 线 + stockstats 本地计算（与 baostock provider 同模式）
- get_realtime_quotes：腾讯批量实时行情（qt.gtimg.cn），JSON 输出
- 财报 / 新闻 / 内部人：未实现 -> NotImplementedError（由降级链自动切到其它 provider）

网络策略：直连优先、系统代理兜底（见 tradingagents.xu.datasource._get）。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pandas as pd
from stockstats import wrap

from .base import BaseMarketDataProvider
from ..trade_calendar import cn_no_data_reason

# 与 cn_akshare / cn_baostock 保持一致的指标说明表
_INDICATOR_DESCRIPTIONS = {
    "close_50_sma": "50 日均线（SMA）：中期趋势指标。",
    "close_200_sma": "200 日均线（SMA）：长期趋势基准。",
    "close_10_ema": "10 日指数均线（EMA）：短期响应更快。",
    "macd": "MACD：趋势与动量综合指标。",
    "macds": "MACD 信号线（Signal）。",
    "macdh": "MACD 柱状图（Histogram）。",
    "rsi": "RSI：衡量超买/超卖的动量指标。",
    "boll": "布林中轨（20 日均线）。",
    "boll_ub": "布林上轨。",
    "boll_lb": "布林下轨。",
    "atr": "ATR：真实波动幅度均值，用于波动与风控。",
    "vwma": "VWMA：成交量加权均线。",
    "mfi": "MFI：资金流量指标。",
}


def _tencent_symbol(symbol: str) -> str:
    """'600519.SH' / '600519' -> 'sh600519'；非 A 股代码抛 NotImplementedError 让链条降级。"""
    s = str(symbol).strip().upper()
    if s.endswith((".SH", ".SZ", ".BJ")):
        code, suffix = s[:-3], s[-2:]
        return {"SH": "sh", "SZ": "sz", "BJ": "bj"}[suffix] + code.zfill(6)
    if s.isdigit() and len(s) == 6:
        if s.startswith(("6", "9")):
            return "sh" + s
        if s.startswith(("0", "2", "3")):
            return "sz" + s
        if s.startswith(("4", "8")):
            return "bj" + s
    raise NotImplementedError(f"xu_direct 仅支持 A 股 6 位代码（收到 {symbol!r}）")


class XuDirectProvider(BaseMarketDataProvider):
    """腾讯直连（xu-agent 数据层）。"""

    @property
    def name(self) -> str:
        return "xu_direct"

    # ---------------- K 线 ----------------
    def get_stock_data(self, symbol: str, start_date: str, end_date: str) -> str:
        from tradingagents.xu.datasource import fetch_kline

        tsym = _tencent_symbol(symbol)
        df = fetch_kline(tsym, "day", 1200)
        if df is None or df.empty:
            return f"No data found for symbol '{symbol}' between {start_date} and {end_date}"
        out = df.rename(columns={"date": "Date", "open": "Open", "high": "High",
                                 "low": "Low", "close": "Close", "volume": "Volume"})
        out = out[(out["Date"] >= pd.to_datetime(start_date)) & (out["Date"] <= pd.to_datetime(end_date))]
        if out.empty:
            return f"No data found for symbol '{symbol}' between {start_date} and {end_date}"
        out = out[["Date", "Open", "High", "Low", "Close", "Volume"]].copy()
        out["Date"] = pd.to_datetime(out["Date"]).dt.strftime("%Y-%m-%d")
        out["Dividends"] = 0.0
        out["Stock Splits"] = 0.0
        header = f"# Stock data for {symbol} from {start_date} to {end_date}\n"
        header += f"# Total records: {len(out)}\n"
        header += f"# Data retrieved on: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
        return header + out.to_csv(index=False)

    # ---------------- 指标 ----------------
    def get_indicators(self, symbol: str, indicator: str, curr_date: str, look_back_days: int) -> str:
        if indicator not in _INDICATOR_DESCRIPTIONS:
            raise ValueError(
                f"Indicator {indicator} is not supported. "
                f"Please choose from: {list(_INDICATOR_DESCRIPTIONS.keys())}"
            )
        from tradingagents.xu.datasource import fetch_kline

        tsym = _tencent_symbol(symbol)
        curr_dt = datetime.strptime(curr_date, "%Y-%m-%d")
        df = fetch_kline(tsym, "day", 600)
        if df is None or df.empty:
            return f"No data found for {symbol} for indicator {indicator}"
        df = df.rename(columns={"date": "date", "open": "open", "high": "high",
                                "low": "low", "close": "close", "volume": "volume"})
        ind_df = df[["date", "open", "high", "low", "close", "volume"]].copy()
        ss = wrap(ind_df)
        series = ss[indicator]
        values_by_date = {}
        for idx, dt_val in enumerate(ind_df["date"]):
            date_str = pd.to_datetime(dt_val).strftime("%Y-%m-%d")
            val = series.iloc[idx]
            values_by_date[date_str] = "N/A" if pd.isna(val) else str(val)

        begin = curr_dt - timedelta(days=look_back_days)
        lines = []
        d = curr_dt
        while d >= begin:
            key = d.strftime("%Y-%m-%d")
            value = values_by_date.get(key)
            if value is None or value == "N/A":
                value = cn_no_data_reason(key)
            lines.append(f"{key}: {value}")
            d -= timedelta(days=1)
        return (
            f"## {indicator} 指标值（{begin.strftime('%Y-%m-%d')} 至 {curr_date}）：\n\n"
            + "\n".join(lines)
            + "\n\n"
            + _INDICATOR_DESCRIPTIONS[indicator]
        )

    # ---------------- 实时行情 ----------------
    def get_realtime_quotes(self, symbols: list[str]) -> str:
        from tradingagents.xu.datasource import _get  # 直连优先、代理兜底

        sym_map = {}
        for s in symbols:
            try:
                sym_map[_tencent_symbol(s)] = s
            except NotImplementedError:
                continue
        if not sym_map:
            return json.dumps({}, ensure_ascii=False)

        result: dict[str, dict] = {}
        items = list(sym_map.keys())
        for i in range(0, len(items), 40):
            part = items[i : i + 40]
            txt = _get("https://qt.gtimg.cn/q=" + ",".join(part), enc="gbk")
            for line in txt.strip().split(";"):
                if "=" not in line:
                    continue
                var = line.split("=")[0].strip()
                if not var.startswith("v_"):
                    continue
                f = line.split('="')[1].rstrip('"').split("~")
                if len(f) < 45:
                    continue
                original = sym_map.get(var[2:])
                if not original:
                    continue
                try:
                    price = float(f[3])
                    prev_close = float(f[4]) if f[4] else None
                    change = round(price - prev_close, 4) if prev_close else None
                    change_pct = round(change / prev_close * 100, 4) if change is not None and prev_close else None
                    result[original] = {
                        "price": price,
                        "open": float(f[5]) if f[5] else None,
                        "high": float(f[33]) if f[33] else None,
                        "low": float(f[34]) if f[34] else None,
                        "previous_close": prev_close,
                        "change": change,
                        "change_pct": change_pct,
                        "volume": float(f[6]) if f[6] else None,
                        "amount": float(f[37]) * 1e4 if len(f) > 37 and f[37] else None,
                        "source": "tencent",
                    }
                except (ValueError, IndexError):
                    continue
        return json.dumps(result, ensure_ascii=False)

    # ---------------- 未实现（交给降级链） ----------------
    def get_fundamentals(self, ticker: str, curr_date: str = None) -> str:
        raise NotImplementedError("xu_direct 不提供基本面数据")

    def get_balance_sheet(self, ticker: str, freq: str = "quarterly", curr_date: str = None) -> str:
        raise NotImplementedError("xu_direct 不提供资产负债表")

    def get_cashflow(self, ticker: str, freq: str = "quarterly", curr_date: str = None) -> str:
        raise NotImplementedError("xu_direct 不提供现金流量表")

    def get_income_statement(self, ticker: str, freq: str = "quarterly", curr_date: str = None) -> str:
        raise NotImplementedError("xu_direct 不提供利润表")

    def get_news(self, ticker: str, start_date: str, end_date: str) -> str:
        raise NotImplementedError("xu_direct 不提供新闻")

    def get_global_news(self, curr_date: str, look_back_days: int = 7, limit: int = 50) -> str:
        raise NotImplementedError("xu_direct 不提供全球新闻")

    def get_insider_transactions(self, symbol: str, curr_date: str = None) -> str:
        raise NotImplementedError("xu_direct 不提供内部人交易")
