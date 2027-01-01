"""日线联动推演。仓位与收益均用百分数；只有用户填报的仓位算已持有。"""
from __future__ import annotations

from collections import defaultdict
from math import floor, isfinite

import numpy as np
import pandas as pd

from .xu_rules import active_structure, analyze, display_status, dunhua_nine


def rank_sectors(series: dict, dates: list[str], strong: bool, limit: int) -> list[dict]:
    """使用上证的同一对交易日起止点；缺价不填零，不强行凑满行业数。"""
    rows = []
    for name, curve in series.items():
        prices = dict(zip(curve["dates"], curve["close"]))
        start, end = prices.get(dates[0]), prices.get(dates[-1])
        if not all(v and isfinite(v) and v > 0 for v in (start, end)):
            continue
        change = round((end / start - 1) * 100, 2)
        if (change > 0 if strong else change < 0):
            rows.append({"industry": name, "change": change})
    rows.sort(key=lambda row: row["change"], reverse=strong)
    return rows[:limit]


def _top_signal(r: dict) -> str | None:
    if active_structure(r["top"]):
        return f"顶部结构 {r['top']['status']}%"
    if dunhua_nine(r["top"], r["td_top"]):
        return "顶部钝化加9"
    return None


def _one_price(df: pd.DataFrame) -> bool:
    return bool(df["high"].iat[-1] == df["low"].iat[-1])


def screen_stock(df: pd.DataFrame, r: dict, strong: bool, days: int) -> dict:
    """形态是候选条件；只把新的日线事件作为当日信号。"""
    close = df["close"].to_numpy(float)
    opening, last = float(df["open"].iat[-1]), close[-1]
    change = round(float(last / close[-days - 1] - 1) * 100, 2)
    short = r["channel"]["short"]
    red = short["state"] == "红"
    flip = red and short["changed"]
    bottom = r["bottom"]
    reasons = []
    signal = False
    if strong:
        box = df.iloc[-21:-1]
        high = float(box["high"].max())
        width = high / float(box["low"].min()) - 1
        rising = close[-21] > close[-41]
        large = last >= opening * 1.03
        if red and rising and width <= 0.10:
            breakout = last > high and large
            reasons.append(f"横盘振幅 {width:.1%}，{'大阳突破' if breakout else '待突破'}")
            signal = breakout
        averages = [float(np.mean(close[-n:])) for n in (5, 10, 20, 30)]
        before = [float(np.mean(close[-n-1:-1])) for n in (5, 10, 20, 30)]
        spread = max(before) / min(before) - 1
        if red and close[-31:-1].mean() > close[-51:-21].mean() and spread <= 0.03:
            crossed = large and opening < min(averages) and last > max(averages)
            reasons.append(f"四均线间距 {spread:.1%}，{'一阳穿线' if crossed else '待穿线'}")
            signal |= bool(crossed)
        if flip:
            reasons.append("当日突破短期趋势")
            signal = True
    else:
        window = close[-days - 1:]
        peak = int(np.argmax(window))
        segment = window[peak:]
        drawdown = float(last / segment[0] - 1)
        distance = np.abs(np.diff(segment)).sum()
        smooth = (segment[0] - last) / distance if distance else 0
        volume_ratio = r["vol_ratio_5_20"]
        if drawdown <= -0.15 and smooth >= 0.45 and volume_ratio is not None and volume_ratio < 1:
            reasons.append(f"缩量超跌，距区间收盘高点 {drawdown:.1%}，流畅度 {smooth:.0%}，5/20均量比 {volume_ratio:.2f}")
        if active_structure(bottom):
            reasons.append(f"底部结构 {bottom['status']}%（{bottom['turn_date']} 转折，{bottom['event'] or '存续'}）")
            signal = bottom["event"] == "形成"
        elif dunhua_nine(bottom, r["td_bottom"]):
            reasons.append("底部钝化加9，需复核指数与分时")
        elif display_status(bottom) == "dunhua":
            reasons.append("底部钝化，待转折")
        if flip and reasons:
            reasons.append("当日突破短期趋势")
            signal = True

    veto = _top_signal(r)
    if _one_price(df):
        veto = "一字线，无法确认成交"
    return {"change": change, "close": r["close"], "reasons": reasons,
            "veto": veto, "signal": bool(signal and not veto)}


def check_holding(position: dict, df: pd.DataFrame, r: dict, benchmark: dict) -> dict:
    """按成本检查低点触价；入场日只看收盘，不把成交前低价当作止损。"""
    cost, entry = position["cost"], position.get("entry")
    stop = round(cost * 0.9, 4)
    dates = df["date"].dt.strftime("%Y-%m-%d")
    last = float(df["close"].iat[-1])
    gain = (last / cost - 1) * 100
    notes, exits = [], []
    if entry:
        if entry < dates.iat[0]:
            notes.append("入场早于行情窗口，止损检查仅覆盖可用区间")
        lows = df["low"].where(dates != entry, df["close"])
        hits = dates[(dates >= entry) & (lows <= stop)]
    else:
        hits = dates.iloc[-1:] if df["low"].iat[-1] <= stop else dates.iloc[:0]
        notes.append("未填入场日，仅核对末日低点")
    if len(hits):
        exits.append(f"{hits.iat[0]} 触及成本止损线")
    market_gain = None
    if entry in benchmark and entry in set(dates):
        market_gain = (benchmark[r["asof"]] / benchmark[entry] - 1) * 100
        if market_gain > 0 and gain + 1e-9 >= 3 * market_gain:
            if _one_price(df) and last > df["close"].iat[-2]:
                notes.append("一字上涨，三倍止盈需人工复核")
            else:
                exits.append("持有期涨幅达到同期上证三倍")
    else:
        notes.append("无同日起点，不比较三倍涨幅")
    short = r["channel"]["short"]
    if gain > 0:
        if short["state"] == "红" and (top := _top_signal(r)):
            turn = r["top"].get("turn_date")
            if active_structure(r["top"]) and (not entry or not turn or turn <= entry):
                notes.append("顶部转折未确认晚于入场，人工复核")
            else:
                exits.append(f"盈利且{top}")
        elif short["state"] == "绿" and short["changed"]:
            exits.append("盈利中跌破短期趋势")
    locked = _one_price(df) and last < df["close"].iat[-2]
    if locked:
        notes.append("一字下跌，不能假定卖出成交")
    return {"close": round(last, 3), "gain": round(gain, 2), "stop": stop,
            "market_gain": round(market_gain, 2) if market_gain is not None else None,
            "exit": bool(exits), "locked": locked, "notes": exits + notes}


def allocate(cap: float, holdings: list[dict], stocks: list[dict], known: bool,
             stock_cap: float, sector_cap: float, pause: str | None) -> dict:
    """既有仓位先处理退出，再按比例压缩；未成交的卖出不释放新增额度。"""
    total = round(sum(h["weight"] for h in holdings), 4)
    fixed = sum(h["weight"] for h in holdings if h["locked"])
    free = sum(h["weight"] for h in holdings if not h["locked"] and not h["exit"])
    ratio = min(1.0, max(0.0, cap - fixed) / free) if free else 1.0
    used = defaultdict(float)
    for h in holdings:
        weight = h["weight"]
        used[h["industry"]] += weight
        if h["locked"]:
            h["target"] = weight
        elif h["exit"] or cap == 0:
            h["target"] = 0
        else:
            h["target"] = floor(weight * ratio * 10000 + 1e-8) / 10000
        if total > cap and (h["target"] < weight or h["locked"]):
            h["notes"].append("组合超过大盘上限")
    if not known:
        pause = "未提供完整仓位，仅观察"
    elif any(h.get("missing") for h in holdings):
        pause = "持仓行情或行业不完整，暂停新增"
    elif total >= cap:
        pause = "已达大盘上限" if total == cap else "先处理组合超限"
    elif any(h["exit"] for h in holdings):
        pause = "先复核持仓退出信号"
    budget = 0 if pause else round(cap - total, 4)
    remaining = budget
    held = {h["code"] for h in holdings}
    for s in stocks:
        s["add"] = 0
        if s["code"] in held:
            s["status"] = "已持有"
        elif s["veto"] or not s["reasons"]:
            s["status"] = s["veto"] or "未入选"
        elif not s["signal"]:
            s["status"] = "观察形态"
        elif pause:
            s["status"] = "仅观察"
        else:
            room = min(stock_cap, sector_cap - used[s["industry"]], remaining)
            s["add"] = max(0, round(room, 4))
            remaining = round(remaining - s["add"], 4)
            used[s["industry"]] += s["add"]
            s["status"] = "模拟新增" if s["add"] else "额度已用完"
    return {"held": total if known else None, "cap": cap, "pause": pause,
            "budget": budget, "added": round(budget - remaining, 4),
            "excess": round(max(0, total - cap), 4), "blocked": round(max(0, fixed - cap), 4)}


def build_plan(index: pd.DataFrame, market: dict, sectors: list[dict], universe: dict, frames: dict,
               positions: list[dict], *, days: int, cash_only: bool, stock_cap: float,
               sector_cap: float, ceiling: float, report_pct: float | None = None,
               warning: str | None = None) -> dict:
    dates = index["date"].dt.strftime("%Y-%m-%d").tolist()
    benchmark = dict(zip(dates, index["close"].tolist()))
    ch = market["channel"]
    strong = ch["short"]["state"] == "红"
    if ch["position_pct"] is None:
        raise ValueError("通道状态未确认，不能推算大盘仓位")
    cap = min(ceiling, ch["position_pct"] * 100 if report_pct is None else report_pct)
    pause = warning or _top_signal(market)
    by_code = {p["code"]: p for p in positions}
    stocks, holdings, skipped = [], [], []
    for code, item in universe.items():
        df = frames.get(code)
        base = {"code": code, "name": item["name"], "industry": item["industry"]}
        position = by_code.get(code)
        if (df is None or len(df) < max(120, days + 1) or df["date"].iat[-1] != index["date"].iat[-1]
                or not df["volume"].iat[-1] > 0):
            skipped.append(code)
            if position:
                holdings.append({**base, **position, "missing": True, "locked": True,
                                 "exit": False, "notes": ["无同日有效行情，保留原仓位"]})
            continue
        r = analyze(df, item["name"], code)
        if position:
            risk = check_holding(position, df, r, benchmark)
            holdings.append({**base, **position, **risk, "missing": not item["industry"]})
        if item["selected"] and "ST" not in item["name"].upper():
            if not df["date"].iloc[-days - 1:].reset_index(drop=True).equals(
                index["date"].iloc[-days - 1:].reset_index(drop=True)
            ):
                skipped.append(code)
                continue
            stocks.append({**base, **screen_stock(df, r, strong, days)})
    rank = {s["industry"]: i for i, s in enumerate(sectors)}
    stocks.sort(key=lambda s: (not s["signal"], not s["reasons"], rank[s["industry"]],
                               -s["change"] if strong else s["change"], s["code"]))
    budget = allocate(cap, holdings, stocks, bool(positions or cash_only), stock_cap, sector_cap, pause)
    return {"asof": dates[-1], "start": dates[-days - 1], "strong": strong,
            "market": {"close": market["close"], "trend": market["trend_state"], "report_pct": report_pct,
                       "baseline": ch["position_pct"] * 100, "bottom": market["bottom"]["label"],
                       "top": market["top"]["label"]},
            "warning": warning, "sectors": sectors, "stocks": stocks, "skipped": skipped,
            "holdings": holdings, "budget": budget}
