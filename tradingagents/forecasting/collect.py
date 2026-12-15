"""Explicit network collection; inference commands never invoke this module."""

from __future__ import annotations

import argparse
import hashlib
import json
import socket
import sqlite3
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from scripts.factor_search_data import fetch_adjusted

from .data import BAR_COLUMNS, build_dataset


def result_frame(result) -> pd.DataFrame:
    if result.error_code != "0":
        raise RuntimeError(f"Baostock error {result.error_code}: {result.error_msg}")
    rows = []
    while result.next():
        rows.append(result.get_row_data())
    if result.error_code != "0":
        raise RuntimeError(f"Baostock pagination error {result.error_code}: {result.error_msg}")
    return pd.DataFrame(rows, columns=result.fields)


def collect(start: str, end: str, calendar_end: str, symbols: list[str],
            factor_symbols: list[str], output: Path) -> dict:
    import baostock as bs

    if output.exists():
        raise ValueError(f"Output exists: {output}; use a new data snapshot directory")
    if not pd.Timestamp(start) < pd.Timestamp(end) <= pd.Timestamp(calendar_end):
        raise ValueError("Require start < end <= calendar_end")
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    completed = now.date() if now.time() >= time(15, 10) else now.date() - timedelta(days=1)
    if pd.Timestamp(end) > pd.Timestamp(completed):
        raise ValueError("Collection end must be a completed date")
    for symbol in [*symbols, *factor_symbols]:
        if len(symbol) != 8 or symbol[:2] not in ("sh", "sz") or not symbol[2:].isdigit():
            raise ValueError("Collector supports explicit sh/sz symbols only")
    socket.setdefaulttimeout(20)
    login = bs.login()
    if login.error_code != "0":
        raise RuntimeError(f"Baostock login: {login.error_code} {login.error_msg}")
    frames, raw_frames, source_info, factor_series = [], {}, {}, {}
    try:
        full_calendar = result_frame(bs.query_trade_dates(start_date=start, end_date=calendar_end))
        expected = pd.date_range(start, calendar_end, freq="D")
        if (full_calendar.empty or not pd.DatetimeIndex(pd.to_datetime(
                full_calendar["calendar_date"])).equals(expected)
                or not full_calendar["is_trading_day"].isin(["0", "1"]).all()):
            raise ValueError("Incomplete provider calendar; refusing weekday extrapolation")
        calendar = pd.DatetimeIndex(pd.to_datetime(full_calendar.loc[
            full_calendar["is_trading_day"] == "1", "calendar_date",
        ]))
        for symbol in symbols:
            code = symbol[:2] + "." + symbol[2:]
            fields = "date,code,open,high,low,close,volume,amount,adjustflag,turn,tradestatus"
            raw = result_frame(bs.query_history_k_data_plus(
                code, fields, start_date=start, end_date=end, frequency="d", adjustflag="2",
            ))
            if raw.empty:
                raise ValueError(f"No adjusted history for {symbol}")
            if not raw["code"].eq(code).all() or not raw["adjustflag"].eq("2").all():
                raise ValueError(f"Unexpected symbol/adjustment for {symbol}")
            raw_frames[symbol] = raw
            active = raw.loc[raw["tradestatus"] == "1"].copy()
            active["date"] = pd.to_datetime(active["date"])
            for name in [*BAR_COLUMNS, "turn"]:
                active[name] = pd.to_numeric(active[name], errors="raise")
            if not active["date"].between(pd.Timestamp(start), pd.Timestamp(end)).all():
                raise ValueError(f"Out-of-range bars for {symbol}")
            active["symbol"] = symbol
            active = active.rename(columns={"turn": "turnover"})
            frames.append(active[["date", "symbol", *BAR_COLUMNS, "turnover"]])
            factor_series[symbol] = active.set_index("date")["close"]
            source_info[symbol] = {
                "provider": "baostock", "method": "query_history_k_data_plus",
                "code": code, "fields": fields, "adjustflag": "2",
                "excluded_suspended_rows": int((raw["tradestatus"] != "1").sum()),
                "observed_rows": len(active),
            }
            print(f"{symbol}: {len(active)} adjusted OHLCV/amount rows", flush=True)
        for symbol in factor_symbols:
            code = symbol[:2] + "." + symbol[2:]
            raw = result_frame(bs.query_history_k_data_plus(
                code, "date,close", start_date=start, end_date=end, frequency="d", adjustflag="2",
            ))
            if raw.empty:
                if symbol != "sh000688":
                    raise ValueError(f"Required factor unavailable: {symbol}")
                series, sources = fetch_adjusted(symbol, start, end)
                factor_series[symbol] = series
                source_info[symbol] = {
                    "provider": "Tencent fqkline (index-only fallback)", "sources": sources,
                    "reason": "Baostock returned no index rows", "observed_rows": len(series),
                }
            else:
                raw_frames[symbol] = raw
                factor_series[symbol] = pd.Series(
                    pd.to_numeric(raw["close"], errors="raise").to_numpy(),
                    index=pd.DatetimeIndex(pd.to_datetime(raw["date"])), name=symbol,
                )
                source_info[symbol] = {
                    "provider": "baostock", "method": "query_history_k_data_plus",
                    "code": code, "observed_rows": len(raw),
                }
            print(f"{symbol}: {len(factor_series[symbol])} factor closes", flush=True)
    finally:
        bs.logout()
    bars = pd.concat(frames, ignore_index=True).sort_values(["date", "symbol"])
    factors = pd.DataFrame(factor_series).sort_index()
    factors.index.name = "date"
    for symbol, series in factor_series.items():
        if (not series.index.is_unique or not series.index.isin(calendar).all()
                or not np.isfinite(series).all() or (series <= 0).any()):
            raise ValueError(f"Invalid factor series {symbol}")
    build_dataset(bars, calendar, adjustment="qfq", volume_unit="shares", factors=factors)
    output.mkdir(parents=True, exist_ok=False)
    raw_dir = output / "raw"
    raw_dir.mkdir()
    for symbol, raw in raw_frames.items():
        raw.to_csv(raw_dir / f"{symbol}.csv", index=False)
    bars.to_csv(output / "bars.csv", index=False)
    pd.DataFrame({"date": calendar}).to_csv(output / "calendar.csv", index=False)
    full_calendar.to_csv(output / "provider_calendar.csv", index=False)
    factors.to_csv(output / "factors.csv")
    audit = {
        "start": start, "end": end, "calendar_end": calendar_end,
        "adjustment": "qfq", "volume_unit": "shares", "amount_unit": "CNY",
        "turnover_unit": "percent", "fetched_at": now.isoformat(),
        "calendar_provider": "baostock.query_trade_dates",
        "sources": source_info,
        "warning": "Frozen adjusted snapshot, not point-in-time corporate-action data",
        "sha256": {name: hashlib.sha256((output / name).read_bytes()).hexdigest()
                   for name in ("bars.csv", "calendar.csv", "factors.csv")},
    }
    with sqlite3.connect(output / "history.sqlite") as connection:
        connection.execute(
            "CREATE TABLE bars (date TEXT, symbol TEXT, open REAL, high REAL, low REAL, "
            "close REAL, volume REAL, amount REAL, turnover REAL, PRIMARY KEY(symbol,date))"
        )
        stored = bars.copy()
        stored["date"] = stored["date"].dt.strftime("%Y-%m-%d")
        stored.to_sql("bars", connection, if_exists="append", index=False)
        connection.execute("CREATE INDEX bars_by_date ON bars(date)")
        pd.DataFrame({"date": calendar.strftime("%Y-%m-%d")}).to_sql(
            "sessions", connection, index=False,
        )
        factors.reset_index().assign(
            date=lambda x: x["date"].dt.strftime("%Y-%m-%d"),
        ).to_sql("factor_closes", connection, index=False)
        connection.execute("CREATE TABLE metadata (json TEXT NOT NULL)")
        connection.execute("INSERT INTO metadata VALUES (?)", (json.dumps(audit),))
    (output / "manifest.json").write_text(json.dumps(audit, indent=2), encoding="utf-8")
    return audit


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Explicitly collect an adjusted research snapshot")
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--calendar-end", required=True)
    parser.add_argument("--symbols", nargs="+", default=["sh603019", "sh688041", "sh688256"])
    parser.add_argument("--factor-symbols", nargs="+", default=["sh000300", "sh000688"])
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    collect(args.start, args.end, args.calendar_end, args.symbols, args.factor_symbols, args.output)
    print(f"Saved {args.output.resolve()}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
