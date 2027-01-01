"""按同一收盘日复核 8.7 的半周期结构，不将分时行情拼进前复权日线。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from .datasource import cached_kline, completed_days
from .xu_rules import analyze, display_status

SLOTS = {
    30: ("10:00", "10:30", "11:00", "11:30", "13:30", "14:00", "14:30", "15:00"),
    60: ("10:30", "11:30", "14:00", "15:00"),
}


def minute_frame(frame: pd.DataFrame, daily: pd.DataFrame, minutes: int) -> pd.DataFrame:
    source = 60 if minutes == 120 else minutes
    slots = SLOTS[source]
    end = daily.date.iat[-1] + pd.Timedelta(hours=15)
    data = frame.loc[frame.date <= end].reset_index(drop=True)
    bars = len(data) // len(slots) * len(slots)
    if not bars or data.date.iat[-1] != end:
        raise ValueError("分钟线与日线收盘未对齐")
    data = data.tail(bars)
    days = daily.date.tail(bars // len(slots)).dt.strftime("%Y-%m-%d")
    expected = [f"{day} {slot}" for day in days for slot in slots]
    if data.date.dt.strftime("%Y-%m-%d %H:%M").tolist() != expected:
        raise ValueError("分钟线缺根或时间不一致")
    if minutes == 120:
        # 每个交易日上午、下午各两根，不能跨午休或跨日合并。
        data = data.groupby([i // 2 for i in range(bars)]).agg(
            {"date": "last", "open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
        )
    if len(data) < 120:
        raise ValueError("完整K线不足120根")
    return data


def review(symbol: str, cache: Path, *, index: bool = False, count: int = 320) -> dict:
    daily = completed_days(cached_kline(symbol, "day", count, cache, qfq=not index)).tail(count)
    if len(daily) < 120:
        raise ValueError("完整日线不足120根")
    base = analyze(daily)
    results = {240: base}
    errors = {}
    for source in (60, 30):
        targets = (120, 60) if source == 60 else (30,)
        try:
            frame = cached_kline(symbol, f"m{source}", 320, cache, cache_hours=0.05, min_rows=120)
        except (KeyError, ValueError, RuntimeError, OSError, TypeError):
            errors.update({p: "分钟行情不可用" for p in targets})
            continue
        for minutes in targets:
            try:
                results[minutes] = analyze(minute_frame(frame, daily, minutes))
            except ValueError as exc:
                errors[minutes] = str(exc)

    rows = []
    for period in (240, 120, 60, 30):
        row = {"period": "日线" if period == 240 else f"{period}分钟"}
        if period in errors:
            row["error"] = errors[period]
        else:
            res = results[period]
            row.update(asof=res["asof"], bars=res["bars"], td=res["td_text"], dif=res["dif"],
                       bottom=display_status(res["bottom"]), top=display_status(res["top"]),
                       bottom_turn=res["bottom"]["turn_date"] if display_status(res["bottom"]) in ("70", "100") else None,
                       top_turn=res["top"]["turn_date"] if display_status(res["top"]) in ("70", "100") else None)
        rows.append(row)
    # 同向双通道仅作为环境代理。日期先后独立于结构等级，日线按 15:00 确认。
    direction = {"粉+红": "上升", "蓝+绿": "下降"}.get(base["trend_state"])
    checks = []
    if direction:
        first, second = ("top_turn", "bottom_turn") if direction == "上升" else ("bottom_turn", "top_turn")
        for parent, child in zip(rows, rows[1:]):
            if not parent.get(first):
                continue
            start = pd.Timestamp(parent[first])
            if parent["period"] == "日线":
                start += pd.Timedelta(hours=15)
            state = "无法确认" if child.get("error") else "未见后续对应结构"
            if child.get(second) and pd.Timestamp(child[second]) > start:
                state = "观察到后续对应结构"
            labels = "顶→底" if direction == "上升" else "底→顶"
            checks.append(f"{parent['period']}→{child['period']} {labels}：{state}")
    # 没有节假日日历时，周一至周四排除本周；不把未完成的周线算作确认。
    try:
        week = cached_kline(symbol, "week", 320, cache, cache_hours=6)
        last = daily.date.iat[-1]
        friday = last - pd.Timedelta(days=(last.weekday() - 4) % 7)
        week = week[week.date <= friday].tail(320)
        if (len(week) < 120 or week.date.iat[-1].to_period("W") != friday.to_period("W")
                or week.date.dt.to_period("W").duplicated().any()):
            raise ValueError("完整周线不足或日期滞后")
        r = analyze(week)
        rows.append({"period": "周线", "asof": r["asof"], "bars": r["bars"], "td": r["td_text"],
                     "dif": r["dif"], "bottom": display_status(r["bottom"]), "top": display_status(r["top"])})
    except (KeyError, ValueError, RuntimeError, OSError, TypeError):
        rows.append({"period": "周线", "error": "完整周线不足或不可用"})
    rows.append({"period": "90分钟", "error": "无已核验的分段规则，不推算"})
    return {"symbol": symbol, "asof": base["asof"], "environment": direction or "趋势未统一",
            "rows": rows, "checks": checks}
