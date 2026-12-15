# -*- coding: utf-8 -*-
"""校准「徐老师实盘仓位」近似模型：用仓位图里的操作记录做基准，网格搜索日线模型参数。

基准（来自 `徐老师/日报/徐老师仓位趋势图_2026.06-09.svg` 的事件记录）：
    日期        仓位（成）  说明
    06/01        6        持仓快照
    06/08        4        按上周五规则减2成
    06/15        6        按规则加2成（6/17 确认最终满仓）
    06/16       10        次日上午再加4成
    06/26        4        6/26–29 防守调整（破趋势）
    06/30        6        趋势突破加2成
    07/03        4        按 7/2 收盘破长期趋势减2成（回到4成底仓）
    07/09       10        90分钟底部结构买2成 + 120分钟底部结构再买4成
    07/14        4        底部钝化消失，纠错卖出6成（回低仓）
    08/07        8        突破短期趋势加2成，仓位至8成
    08/19        6        60分钟顶部结构减2成（8/21 确认）
    08/27        8        突破短期趋势加2成（9/1 确认）
    09/11        6        跌破短期趋势减2成
    09/21        8        突破短期趋势加2成
    09/28        6        执行 9/24 收盘后减2成的计划（9/29 确认）
    09/30        6        持仓快照

模型（只用日线可得的信号）：
    仓位 = floor + w_long·[长线粉] + w_short·[短线红] + w_struct·[日线底部结构100%活跃] - w_top·[日线顶部结构100%活跃]
    并 clip 到 [floor, 1.0]
"""
from __future__ import annotations

import sys
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd

from tradingagents.xu.datasource import fetch_kline
from tradingagents.xu.xu_rules import analyze
from scripts.xu_leader_sim import market_state_series

# 他仓位图里的锚点（日期 → 仓位，成）
ANCHORS = [
    ("2026-06-01", 6), ("2026-06-08", 4), ("2026-06-15", 6), ("2026-06-16", 10),
    ("2026-06-26", 4), ("2026-06-30", 6), ("2026-07-03", 4), ("2026-07-09", 10),
    ("2026-07-14", 4), ("2026-08-07", 8), ("2026-08-19", 6), ("2026-08-27", 8),
    ("2026-09-11", 6), ("2026-09-21", 8), ("2026-09-28", 6), ("2026-09-30", 6),
]


def his_series(days: list[str]) -> dict[str, float]:
    """锚点 → 每日实盘仓位（阶梯）。"""
    out: dict[str, float] = {}
    cur = None
    for day in days:
        for d, pos in ANCHORS:
            if d <= day:
                cur = pos
        out[day] = (cur or 0) / 10.0
    return out


def daily_features(idx: pd.DataFrame, days: list[str]) -> dict[str, dict]:
    """每日特征：长线粉 / 短线红 / 日线底部结构100%活跃 / 日线顶部结构100%活跃。"""
    states = market_state_series(idx)
    out: dict[str, dict] = {}
    for day in days:
        st = states.get(day) or {}
        r = analyze(idx[idx["date"] <= day].reset_index(drop=True), "上证指数")
        b, t = r["bottom"], r["top"]
        out[day] = {
            "long": 1.0 if st.get("long") == "粉" else 0.0,
            "short": 1.0 if st.get("short") == "红" else 0.0,
            "struct": 1.0 if (b["status"] == "100" and not b.get("corrected")) else 0.0,
            "top": 1.0 if (t["status"] == "100" and not t.get("corrected")) else 0.0,
        }
    return out


def main() -> None:
    idx = fetch_kline("sh000001", "day", 800)
    days = [str(d)[:10] for d in idx["date"] if "2026-06-01" <= str(d)[:10] <= "2026-09-30"]
    truth = his_series(days)
    feats = daily_features(idx, days)

    best = []
    for floor, wl, ws, wst, wt in product([0.2, 0.4], [0.0, 0.2], [0.0, 0.2, 0.4], [0.0, 0.2, 0.4], [0.0, 0.2]):
        mae, big = 0.0, 0
        for day in days:
            f = feats[day]
            pos = floor + wl * f["long"] + ws * f["short"] + wst * f["struct"] - wt * f["top"]
            pos = max(floor, min(1.0, pos))
            err = abs(pos - truth[day])
            mae += err
            if err >= 0.2:
                big += 1
        best.append((mae / len(days), big, floor, wl, ws, wst, wt))

    best.sort()
    print("Top 6 参数组合（MAE 越小越贴近他的实盘）：")
    print(f"  {'MAE':>6} {'偏差≥2成的天数':>10}  {'底仓':>4} {'长粉':>4} {'短红':>4} {'结构':>4} {'顶部':>4}")
    for mae, big, floor, wl, ws, wst, wt in best[:6]:
        print(f"  {mae*100:>5.1f}% {big:>10}  {floor:>4.1f} {wl:>4.1f} {ws:>4.1f} {wst:>4.1f} {wt:>4.1f}")

    mae, big, floor, wl, ws, wst, wt = best[0]
    print(f"\n最优：底仓 {floor:.1f} + 长粉×{wl:.1f} + 短红×{ws:.1f} + 结构×{wst:.1f} - 顶部×{wt:.1f}（MAE {mae*100:.1f}%）")
    print(f"\n{'日期':11s} {'他的实盘':>8} {'模型':>6} {'差异':>6}   长线/短线/结构")
    for day in days:
        if day not in {d for d, _ in ANCHORS}:
            continue
        f = feats[day]
        pos = floor + wl * f["long"] + ws * f["short"] + wst * f["struct"] - wt * f["top"]
        pos = max(floor, min(1.0, pos))
        flag = "" if abs(pos - truth[day]) < 0.05 else "  ← 偏差"
        print(f"{day:11s} {truth[day]*10:>7.0f}成 {pos*10:>5.0f}成 {(pos-truth[day])*10:>+5.0f}成   "
              f"{'粉' if f['long'] else '蓝'}/{'红' if f['short'] else '绿'}/{'结构100' if f['struct'] else '—'}{flag}")


if __name__ == "__main__":
    main()
