"""Five-day volume leaders among the current main-board industry holdings."""
from __future__ import annotations

import csv
import math
from datetime import date, datetime, time
from pathlib import Path

from tradingagents.dataflows import trade_calendar

from .datasource import to_tencent_symbol

_CLOSE_READY = time(15, 5)
_DAYS = 5
_TOP = 10


def _trading_window(snapshot: dict, now: datetime) -> tuple[list[date], date]:
    try:
        quote_date = datetime.strptime(str(snapshot.get("date")), "%Y-%m-%d").date()
        updated = datetime.fromisoformat(str(snapshot.get("updated")))
    except (ValueError, TypeError):
        raise ValueError("行情快照缺少有效的数据日期或更新时间") from None
    # The calendar's weekday-only fallback cannot establish consecutive trading days.
    dates, date_set = trade_calendar._load_cn_trade_dates()
    today = now.date()
    if not dates or dates[-1] < today or dates[0] > today:
        raise ValueError("交易日历不可用或未覆盖当前日期，无法确认连续交易日")
    completed = [
        d for d in dates
        if d < today or (d == today and now.time().replace(tzinfo=None) >= _CLOSE_READY)
    ]
    if not completed:
        raise ValueError("交易日历没有已完成交易日")
    if quote_date not in date_set or quote_date > today:
        raise ValueError("行情快照的数据日期不在有效交易日历中")
    updated = updated.replace(tzinfo=trade_calendar.CN_TZ) if updated.tzinfo is None else updated.astimezone(trade_calendar.CN_TZ)
    latest = completed[-1]
    anchor = min(latest, quote_date)
    # A same-day snapshot made before the close cannot certify the final daily volume.
    if anchor == quote_date and updated < datetime.combine(anchor, _CLOSE_READY, trade_calendar.CN_TZ):
        completed = [d for d in completed if d < anchor]
        if not completed:
            raise ValueError("没有完整收盘的行情快照")
        anchor = completed[-1]
    window = [d for d in dates if d <= anchor][-_DAYS:]
    if len(window) != _DAYS:
        raise ValueError("交易日历不足五个交易日")
    return window, latest


def _read_volumes(path: Path, dates: list) -> dict:
    wanted = {d.isoformat() for d in dates}
    values: dict[str, float | None] = {}
    try:
        modified = datetime.fromtimestamp(path.stat().st_mtime, trade_calendar.CN_TZ)
        with path.open(encoding="utf-8-sig", newline="") as fp:
            for row in csv.DictReader(fp):
                day = (row.get("date") or "")[:10]
                if day not in wanted:
                    continue
                if day in values:
                    values[day] = None
                    continue
                try:
                    volume = float(row.get("volume") or "")
                    values[day] = volume if math.isfinite(volume) and volume >= 0 else None
                except ValueError:
                    values[day] = None
        # In particular, an intraday-written bar is not a completed daily bar.
        last = dates[-1]
        if modified < datetime.combine(last, _CLOSE_READY, trade_calendar.CN_TZ):
            values.pop(last.isoformat(), None)
    except (OSError, csv.Error, UnicodeError):
        return {}
    return values


def industry_volume_streak(holdings: list[dict], cache_dir: Path, snapshot: dict,
                           now: datetime | None = None) -> dict:
    """Rank each day's known volumes; only return stocks provably in every top ten."""
    now = now or trade_calendar.now_cn()
    now = now.replace(tzinfo=trade_calendar.CN_TZ) if now.tzinfo is None else now.astimezone(trade_calendar.CN_TZ)
    try:
        window, latest = _trading_window(snapshot, now)
    except ValueError as exc:
        return {"dates": [], "items": [], "coverage": [], "error": str(exc)}

    dates = [d.isoformat() for d in window]
    volumes = {
        h["code"]: _read_volumes(Path(cache_dir) / "kline" / f'{to_tencent_symbol(h["code"])}_day.csv', window)
        for h in holdings
    }
    daily: dict[str, list] = {h["code"]: [] for h in holdings}
    coverage = []
    for date in dates:
        known = [(h["code"], volumes[h["code"]].get(date)) for h in holdings]
        missing = sum(value is None for _, value in known)
        ranked = sorted(((code, value) for code, value in known if value is not None and value > 0),
                        key=lambda x: (-x[1], x[0]))
        coverage.append({"date": date, "available": len(holdings) - missing, "missing": missing})
        for rank, (code, volume) in enumerate(ranked, 1):
            # Missing bars might have ranked ahead; the bound avoids false positives.
            if rank + missing <= _TOP:
                daily[code].append({"date": date, "volume": volume, "rank": rank, "rank_max": rank + missing})

    items = [
        {**h, "daily_volume_ranks": daily[h["code"]]}
        for h in holdings if len(daily[h["code"]]) == _DAYS
    ]
    items.sort(key=lambda h: (h["daily_volume_ranks"][-1]["rank"], h["code"]))
    warnings = []
    if dates[-1] < latest.isoformat():
        warnings.append(f"缓存截至 {dates[-1]}，尚未覆盖最近已完成交易日 {latest.isoformat()}")
    if any(day["missing"] for day in coverage):
        warnings.append("部分持仓日K缺失或停牌无法确认，只展示可确定连续前10的股票，可能漏选")
    return {"dates": dates, "items": items, "coverage": coverage, "warning": "；".join(warnings)}
