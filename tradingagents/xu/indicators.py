# -*- coding: utf-8 -*-
"""基础指标：MACD(12,26,9)、九转、均线、摆动点、多空通道（纯函数）。

移植自 xu-agent（`xuagent/indicators.py`），并补充：
- `duokong_channel`：多空通道（仿交易师口径，EMA(H,25)/EMA(L,25) 与 EMA(H,90)/EMA(L,90)）+ 四象限仓位
- `td_display` / `channel_trend_text`：前端列文案
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def ema(values, span: int) -> np.ndarray:
    return pd.Series(values, dtype="float64").ewm(span=span, adjust=False).mean().to_numpy()


def macd(closes, fast: int = 12, slow: int = 26, signal: int = 9):
    """返回 (dif, dea, bar)。bar = 2*(dif-dea)，正为红角线、负为绿角线（国内口径）。"""
    dif = ema(closes, fast) - ema(closes, slow)
    dea = ema(dif, signal)
    bar = 2.0 * (dif - dea)
    return dif, dea, bar


def sig2(x):
    """徐老师口径：取左边第一个非 0 的两位数字（-1.5804 -> -15，-0.806 -> -80）。仅用于同数量级比较/展示。"""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    s = f"{abs(float(x)):.10f}"
    digs, started = [], False
    for ch in s:
        if ch == ".":
            continue
        if not started and ch == "0":
            continue
        started = True
        digs.append(ch)
        if len(digs) == 2:
            break
    if not digs:
        return 0.0
    v = float("".join(digs))
    return -v if x < 0 else v


def trunc_sig2(x: float) -> float:
    """按原数量级截断保留左边前两位有效数字（跨数量级单调可比，如 -10.2->-10.0, -9.9->-9.9）。"""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return 0.0
    ax = abs(float(x))
    if ax < 1e-12:
        return 0.0
    unit = 10.0 ** (math.floor(math.log10(ax)) - 1)
    q = math.floor(ax / unit + 1e-9) * unit
    return -q if x < 0 else q


def dif_ge(a: float, b: float) -> bool:
    """钝化、转折和纠错统一截取两位有效数，保留符号和数量级。"""
    return (a is not None and b is not None and math.isfinite(a) and math.isfinite(b)
            and trunc_sig2(a) >= trunc_sig2(b))


def bar_runs(bar) -> list[dict]:
    """红绿角线段：[{'color': '红'/'绿', 'start': i, 'end': j}, ...]"""
    runs, cur = [], None
    for i, v in enumerate(bar):
        if v == 0:  # 零柱既不算确认根数，也不把同色峰隔开
            continue
        c = "红" if v > 0 else "绿"
        if cur is None or cur["color"] != c:
            if cur:
                runs.append(cur)
            cur = {"color": c, "start": i, "end": i}
        else:
            cur["end"] = i
    if cur:
        runs.append(cur)
    return runs


def td_count(closes, direction: str = "bottom", ref: int = 4) -> int:
    """九转（TD）计数：底部=连续收盘低于 4 天前收盘；顶部=连续收盘高于 4 天前收盘。"""
    n = len(closes)
    cnt, i = 0, n - 1
    while i >= ref:
        if direction == "bottom" and closes[i] < closes[i - ref]:
            cnt += 1
        elif direction == "top" and closes[i] > closes[i - ref]:
            cnt += 1
        else:
            break
        i -= 1
    # 8.4：第一根之前必须是反向比较；窗口截断、相等都不足以确认起点。
    if i < ref or not cnt:
        return 0
    opposite = closes[i] > closes[i - ref] if direction == "bottom" else closes[i] < closes[i - ref]
    return cnt if opposite else 0


def ma_series(closes, n: int) -> np.ndarray:
    return pd.Series(closes, dtype="float64").rolling(n).mean().to_numpy()


def swing_points(values, order: int = 4, lookback: int = 200, mode: str = "low") -> list[int]:
    """摆动高低点索引（合并邻近点保留极值）。"""
    vals = np.asarray(values, dtype="float64")
    n = len(vals)
    idx = []
    for i in range(max(order, n - lookback), n - order):
        w = vals[i - order : i + order + 1]
        if mode == "low" and vals[i] == w.min():
            idx.append(i)
        elif mode == "high" and vals[i] == w.max():
            idx.append(i)
    merged = []
    for i in idx:
        if merged and i - merged[-1] < order:
            if (mode == "low" and vals[i] < vals[merged[-1]]) or (
                mode == "high" and vals[i] > vals[merged[-1]]
            ):
                merged[-1] = i
        else:
            merged.append(i)
    return merged


# ---------------------------------------------------------------- 多空通道（移植版新增）
def _channel_side(upper: np.ndarray, lower: np.ndarray, closes: np.ndarray,
                  up_state: str, down_state: str) -> dict:
    """滞回状态机：收盘站上上轨 -> 翻多；跌破下轨 -> 翻空；通道内保持原状态。"""
    state, since, previous = None, None, None
    for i in range(len(closes)):
        c = float(closes[i])
        new = None
        if c > upper[i]:
            new = up_state
        elif c < lower[i]:
            new = down_state
        if new and new != state:
            previous, state, since = state, new, i
    return {"state": state, "since": since, "previous": previous}


def duokong_channel(highs, lows, closes, dates=None,
                    short_span: int = 25, long_span: int = 90) -> dict:
    """多空通道（仿交易师口径）：上轨 EMA(H,n)、下轨 EMA(L,n) + 四象限仓位。

    - 短线：EMA(H,25)/EMA(L,25)，红=站上上轨、绿=跌破下轨；
    - 长线：EMA(H,90)/EMA(L,90)，粉=翻多、蓝=翻空；
    - 四象限仓位（课程 8.2）：长粉+短红=满仓 / 长粉+短绿=6成 / 长蓝+短红=4成 / 长蓝+短绿=空仓。
    """
    highs = np.asarray(highs, dtype="float64")
    lows = np.asarray(lows, dtype="float64")
    closes = np.asarray(closes, dtype="float64")
    dates_arr = np.asarray(dates) if dates is not None else None

    u25, l25 = ema(highs, short_span), ema(lows, short_span)
    u90, l90 = ema(highs, long_span), ema(lows, long_span)

    close = float(closes[-1])
    short = _channel_side(u25, l25, closes, "红", "绿")
    long = _channel_side(u90, l90, closes, "粉", "蓝")

    def _side_info(side: dict, upper: float, lower: float, up_state: str, down_state: str) -> dict:
        state = side["state"] or "未知"
        passed = state == up_state
        if passed:
            flip_to, flip_gap = down_state, (close - lower) / close * 100 if close else 0.0
        else:
            flip_to, flip_gap = up_state, (upper - close) / close * 100 if close else 0.0
        since = side["since"]
        return {
            "upper": round(float(upper), 2), "lower": round(float(lower), 2),
            "state": state, "since": since, "previous": side["previous"],
            "changed": since == len(closes) - 1 and side["previous"] is not None,
            "since_date": (str(dates_arr[since])[:10] if (since is not None and dates_arr is not None) else None),
            "flip_to": flip_to, "flip_gap": round(float(flip_gap), 2),
        }

    short_info = _side_info(short, u25[-1], l25[-1], "红", "绿")
    long_info = _side_info(long, u90[-1], l90[-1], "粉", "蓝")

    key = f"{long_info['state']}{short_info['state']}"
    pos_map = {"粉红": ("满仓", 1.0), "粉绿": ("6成", 0.6), "蓝红": ("4成", 0.4), "蓝绿": ("空仓", 0.0)}
    position, pct = pos_map.get(key, ("无法确认", None))

    return {
        "close": round(close, 2),
        "short": short_info, "long": long_info,
        "short_span": short_span, "long_span": long_span,
        "position": position, "position_pct": pct,
        "note": f"模型近似：EMA(H/L,{short_span}) 与 EMA(H/L,{long_span})，非原版通道或实际仓位",
    }


# ---------------------------------------------------------------- 列文案（移植版新增）
def _td_side_text(cnt: int, label: str) -> str | None:
    if cnt < 6:
        return None
    if cnt <= 9:
        return f"{label}{cnt}"
    return f"{label}9·续{cnt - 9}"


def td_display(bottom_count: int, top_count: int) -> str:
    """九转列文案：<6 不显示；6~8 预警；9=成立；>9 显示 9·续N。"""
    parts = [t for t in (_td_side_text(int(bottom_count or 0), "底"),
                         _td_side_text(int(top_count or 0), "顶")) if t]
    return " ".join(parts) if parts else "—"


def channel_trend_text(ch: dict) -> str:
    """趋势列文案：未过=距突破还差%；已过=距破位还有%。"""
    def one(prefix: str, side: dict, up_state: str) -> str:
        if side.get("state") == "未知":
            return f"{prefix}无法确认"
        passed = side.get("state") == up_state
        gap = float(side.get("flip_gap") or 0.0)
        if passed:
            return f"{prefix}已过(距破{gap:.1f}%)"
        return f"{prefix}未过(差{gap:.1f}%)"

    return f"{one('短', ch.get('short') or {}, '红')}·{one('长', ch.get('long') or {}, '粉')}"
