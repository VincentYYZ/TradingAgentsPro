# -*- coding: utf-8 -*-
"""基础指标：MACD(12,26,9)、九转、均线、摆动点（纯函数）。"""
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


def dif_ge(a: float, b: float) -> bool:
    """DIF「不创新低」比较：数值比较 + 同数量级时按两位有效数字容忍（徐老师取两位数的本意）。"""
    if b is None or a is None:
        return False
    if a >= b:
        return True
    if a == 0 or b == 0:
        return False
    ratio = abs(a) / abs(b)
    if 0.1 <= ratio <= 10:
        unit = 10 ** (math.floor(math.log10(abs(b))) - 1)  # 第二位的单位
        return a >= b - 0.5 * unit
    return False


def bar_runs(bar) -> list[dict]:
    """红绿角线段：[{'color': '红'/'绿', 'start': i, 'end': j}, ...]"""
    runs, cur = [], None
    for i, v in enumerate(bar):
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


def duokong_channel(highs, lows, closes, short_span: int = 25, long_span: int = 90) -> dict:
    """仿交易师「多空通道」（徐小明口径，社区复刻版）。

    口径（已用 2026-09-08 日报量化标准 + 仓位趋势图实盘事件回归）：
    - 短线：上轨 EMA(H, short_span)、下轨 EMA(L, short_span)；
    - 长线：上轨 EMA(H, long_span)、下轨 EMA(L, long_span)；
    - 状态机（滞回）：收盘站上上轨 → 翻多（红/粉）；跌破下轨 → 翻空（绿/蓝）；通道内保持原状态；
    - 四象限仓位（课程 8.2）：长粉+短红=满仓 / 长粉+短绿=6成 / 长蓝+短红=4成 / 长蓝+短绿=空仓。
    """
    closes = np.asarray(closes, dtype="float64")

    def _side(span: int, up_state: str, down_state: str) -> dict:
        upper = ema(highs, span)
        lower = ema(lows, span)
        state, since = None, None
        for i in range(len(closes)):
            if closes[i] > upper[i]:
                if state != up_state:
                    state, since = up_state, i
            elif closes[i] < lower[i]:
                if state != down_state:
                    state, since = down_state, i
        if state is None:
            state = up_state if closes[-1] > (upper[-1] + lower[-1]) / 2 else down_state
        return {
            "upper": round(float(upper[-1]), 2),
            "lower": round(float(lower[-1]), 2),
            "state": state,
            "since": since,
        }

    short = _side(short_span, "红", "绿")
    long = _side(long_span, "粉", "蓝")
    close = float(closes[-1])
    for side, flip_from in ((short, "红"), (long, "粉")):
        if side["state"] == flip_from:
            side["flip_to"] = "绿" if flip_from == "红" else "蓝"
            side["flip_gap"] = round(close - side["lower"], 2)   # 跌破下轨即翻转
        else:
            side["flip_to"] = flip_from
            side["flip_gap"] = round(side["upper"] - close, 2)   # 站上上轨即翻转
        side["flip_gap_pct"] = round(abs(side["flip_gap"]) / close * 100, 2) if close else None
    position, position_pct = {
        ("粉", "红"): ("满仓", 100),
        ("粉", "绿"): ("6成", 60),
        ("蓝", "红"): ("4成", 40),
        ("蓝", "绿"): ("空仓", 0),
    }[(long["state"], short["state"])]
    return {
        "close": round(close, 2),
        "short": short, "long": long,
        "short_span": short_span, "long_span": long_span,
        "position": position, "position_pct": position_pct,
        "note": f"仿交易师口径：短线 EMA(H/L,{short_span})、长线 EMA(H/L,{long_span})；滞回状态机",
    }


def channel_trend_text(ch: dict) -> str:
    """趋势列文案：`短未过(差1.6%)·长已过(距破1.2%)`。

    未过 = 距站上上轨（突破/过趋势）还差 x%；已过 = 距跌破下轨（破位）还有 x%。
    """
    parts = []
    close = float((ch or {}).get("close") or 0)
    for key, name in (("short", "短"), ("long", "长")):
        side = (ch or {}).get(key) or {}
        gap = side.get("flip_gap")
        if not close or gap is None:
            parts.append(f"{name}—")
            continue
        pct = abs(float(gap)) / close * 100
        parts.append(f"{name}已过(距破{pct:.1f}%)" if side.get("state") in ("红", "粉")
                     else f"{name}未过(差{pct:.1f}%)")
    return "·".join(parts)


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
    return cnt


def td_display(bottom: int, top: int) -> str:
    """九转列文案（原版口径）：`底9·续4 顶7`，都不足 6 时显示 `—`。

    - <6 不显示（原版软件 6 之前不显示，避免噪音）；
    - 6~8 预警（快出 9）；9=九转成立；
    - >9 显示"9·续N"（第一个 9 成立后又延续 N 天，"连续多个9"= 单边趋势特征）。
    """
    def one(n: int, name: str) -> str | None:
        if n < 6:
            return None
        if n <= 9:
            return f"{name}{n}"
        return f"{name}9·续{n - 9}"
    parts = [p for p in (one(bottom, "底"), one(top, "顶")) if p]
    return " ".join(parts) if parts else "—"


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
