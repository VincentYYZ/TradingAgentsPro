# -*- coding: utf-8 -*-
"""xu_direct provider：腾讯/新浪直连数据源（徐老师选股移植版自带）。

- **K线**：腾讯 `web.ifzq.gtimg.cn`（`get_stock_data`，输出与其它 provider 一致的 CSV 文本）
- **指标**：腾讯K线 + stockstats 本地计算（`get_indicators`）
- **实时行情**：腾讯 `qt.gtimg.cn` 批量（`get_realtime_quotes`，JSON）
- 财报/新闻 → NotImplementedError，由降级链自动切其它 provider

网络策略：直连优先、系统代理兜底（见 `tradingagents/xu/datasource.py`）。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pandas as pd

from tradingagents.xu import datasource as xu_ds

from .base import BaseMarketDataProvider

INDICATOR_DESCRIPTIONS = {
    "close_50_sma": "50 日均线（SMA）：中期趋势指标。用途：识别趋势方向，并作为动态支撑/阻力参考。",
    "close_200_sma": "200 日均线（SMA）：长期趋势基准。用途：确认大级别趋势，并辅助识别金叉/死叉结构。",
    "close_10_ema": "10 日指数均线（EMA）：短期响应更快。用途：捕捉短线动量变化与潜在入场时机。",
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
    """代码归一化为腾讯符号：600519.SH -> sh600519；000001.SZ -> sz000001；300750 -> sz300750。"""
    s = str(symbol).strip().upper()
    for suffix, prefix in ((".SH", "sh"), (".SZ", "sz"), (".BJ", "bj")):
        if s.endswith(suffix):
            code = s[: -len(suffix)]
            if code.isdigit() and len(code) == 6:
                return prefix + code
            raise NotImplementedError(f"xu_direct 暂不支持该代码：{symbol}")
    if s.isdigit() and len(s) == 6:
        return xu_ds.to_tencent_symbol(s)
    raise NotImplementedError(f"xu_direct 暂不支持该代码：{symbol}")


class XuDirectProvider(BaseMarketDataProvider):
    """腾讯/新浪直连数据源（K线 + 指标 + 实时行情）。"""

    @property
    def name(self) -> str:
        return "xu_direct"

    # ---------------------------------------------------------------- K线
    def get_stock_data(self, symbol: str, start_date: str, end_date: str) -> str:
        ts = _tencent_symbol(symbol)
        try:
            start_dt = pd.Timestamp(start_date)
            end_dt = pd.Timestamp(end_date)
            days = int((end_dt - start_dt).days) + 40
        except Exception:  # noqa: BLE001
            days = 320
        df = xu_ds.fetch_kline(ts, "day", max(60, min(1000, days)))
        if df is None or not len(df):
            return f"No data found for symbol '{symbol}' between {start_date} and {end_date}"

        out = df.copy()
        out["Date"] = pd.to_datetime(out["date"]).dt.strftime("%Y-%m-%d")
        out = out.rename(columns={"open": "Open", "high": "High", "low": "Low",
                                  "close": "Close", "volume": "Volume"})
        out = out[["Date", "Open", "High", "Low", "Close", "Volume"]]
        try:
            s_dt, e_dt = pd.to_datetime(start_date), pd.to_datetime(end_date)
            mask = (pd.to_datetime(out["Date"]) >= s_dt) & (pd.to_datetime(out["Date"]) <= e_dt)
            if mask.any():
                out = out[mask]
        except Exception:  # noqa: BLE001
            pass
        out = out.copy()
        out["Dividends"] = 0.0
        out["Stock Splits"] = 0.0

        header = f"# Stock data for {symbol} from {start_date} to {end_date}\n"
        header += f"# Total records: {len(out)}\n"
        header += f"# Data retrieved on: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
        return header + out.to_csv(index=False)

    # ---------------------------------------------------------------- 指标
    def get_indicators(self, symbol: str, indicator: str, curr_date: str,
                       look_back_days: int) -> str:
        if indicator not in INDICATOR_DESCRIPTIONS:
            raise ValueError(
                f"Indicator {indicator} is not supported. "
                f"Please choose from: {list(INDICATOR_DESCRIPTIONS.keys())}"
            )
        ts = _tencent_symbol(symbol)
        try:
            curr_dt = pd.Timestamp(curr_date)
        except Exception:  # noqa: BLE001
            curr_dt = pd.Timestamp.today()
        look_back = max(int(look_back_days or 0), 30)
        count = max(320, look_back + 90)
        df = xu_ds.fetch_kline(ts, "day", min(1000, count))
        if df is None or not len(df):
            return f"No data found for {symbol} for indicator {indicator}"

        try:
            from stockstats import wrap

            ind_df = df.rename(columns={"date": "date", "open": "open", "high": "high",
                                        "low": "low", "close": "close", "volume": "volume"})
            ind_df = ind_df[["date", "open", "high", "low", "close", "volume"]].copy()
            ind_df["date"] = pd.to_datetime(ind_df["date"], errors="coerce")
            ind_df = ind_df.dropna(subset=["date"]).sort_values("date").reset_index(drop=True)
            ss = wrap(ind_df)
            series = ss[indicator]
            values_by_date = {}
            for i, dt_val in enumerate(ind_df["date"]):
                val = series.iloc[i]
                values_by_date[pd.to_datetime(dt_val).strftime("%Y-%m-%d")] = (
                    "N/A" if pd.isna(val) else str(val)
                )
        except Exception as e:  # noqa: BLE001
            return f"Indicator {indicator} calculation failed for {symbol}: {e}"

        begin = curr_dt - timedelta(days=look_back)
        lines = []
        d = curr_dt
        while d >= begin:
            key = d.strftime("%Y-%m-%d")
            lines.append(f"{key}: {values_by_date.get(key, 'N/A')}")
            d -= timedelta(days=1)

        return (
            f"## {indicator} 指标值（{begin.strftime('%Y-%m-%d')} 至 {curr_dt.strftime('%Y-%m-%d')}）：\n\n"
            + "\n".join(lines)
            + "\n\n"
            + INDICATOR_DESCRIPTIONS[indicator]
        )

    # ---------------------------------------------------------------- 实时行情
    def get_realtime_quotes(self, symbols: list[str]) -> str:
        """批量实时行情（腾讯 qt.gtimg.cn），返回 JSON 字符串，键为原始代码。"""
        out: dict[str, dict] = {}
        tencents: list[str] = []
        mapping: dict[str, str] = {}
        for s in symbols or []:
            try:
                t = _tencent_symbol(s)
            except NotImplementedError:
                continue
            if t not in mapping:
                tencents.append(t)
            mapping[t] = str(s)

        for i in range(0, len(tencents), 40):
            part = tencents[i : i + 40]
            txt = xu_ds._get("https://qt.gtimg.cn/q=" + ",".join(part), enc="gbk")
            for line in txt.strip().split(";"):
                if "=" not in line:
                    continue
                var = line.split("=")[0].strip()
                if not var.startswith("v_"):
                    continue
                try:
                    f = line.split('="')[1].rstrip('"').split("~")
                except IndexError:
                    continue
                if len(f) < 45:
                    continue
                key = mapping.get(var[2:])
                if not key:
                    continue
                try:
                    price, prev = float(f[3]), float(f[4])
                except (TypeError, ValueError):
                    continue

                def _f(idx: int, default: float = 0.0) -> float:
                    try:
                        return float(f[idx]) if f[idx] not in ("", None) else default
                    except (IndexError, TypeError, ValueError):
                        return default

                out[key] = {
                    "name": f[1], "price": price, "open": _f(5), "high": _f(33), "low": _f(34),
                    "previous_close": prev,
                    "change": _f(31, round(price - prev, 4)) if f[31] else round(price - prev, 4),
                    "change_pct": _f(32) if len(f) > 32 and f[32] else None,
                    "volume": _f(6), "amount": _f(37),
                    "turnover": _f(38) if len(f) > 38 else None,
                    "pe": _f(39) if len(f) > 39 else None,
                    "market_cap": _f(45) if len(f) > 45 else None,
                    "time": f[30] if len(f) > 30 else "",
                    "source": "tencent",
                }
        return json.dumps(out, ensure_ascii=False)

    # ---------------------------------------------------------------- 不支持的接口
    def get_fundamentals(self, ticker: str, curr_date: str = None) -> str:
        raise NotImplementedError("xu_direct 不提供财报数据（由降级链切其它 provider）")

    def get_balance_sheet(self, ticker: str, freq: str = "quarterly", curr_date: str = None) -> str:
        raise NotImplementedError("xu_direct 不提供资产负债表")

    def get_cashflow(self, ticker: str, freq: str = "quarterly", curr_date: str = None) -> str:
        raise NotImplementedError("xu_direct 不提供现金流量表")

    def get_income_statement(self, ticker: str, freq: str = "quarterly", curr_date: str = None) -> str:
        raise NotImplementedError("xu_direct 不提供利润表")

    def get_news(self, ticker: str, start_date: str, end_date: str) -> str:
        raise NotImplementedError("xu_direct 不提供新闻数据")

    def get_global_news(self, curr_date: str, look_back_days: int = 7, limit: int = 50) -> str:
        raise NotImplementedError("xu_direct 不提供全球新闻")

    def get_insider_transactions(self, symbol: str, curr_date: str = None) -> str:
        raise NotImplementedError("xu_direct 不提供内部交易数据")
