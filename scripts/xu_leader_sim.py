# -*- coding: utf-8 -*-
"""10 万本金 · 大盘仓位 × 板块龙头 × 徐氏规则链 全流程模拟。

规则（严格按课程口径）：
  1) 大盘决定仓位：上证指数多空通道四象限 → 满仓/6成/4成/空仓（每日）；
  2) 个股决定战场：徐氏规则链（结构买卖 → 纠错 → 趋势离场 → 钝化加9减仓）；
  3) 每只股票的目标仓位 = 大盘仓位标准 ÷ 股票数 × 该股信号仓位；
  4) 全部收盘价成交、100 股整数倍、无手续费（简化）。

用法：
    python scripts/xu_leader_sim.py                      # 默认：电子/机械设备各取可回测的最大市值龙头
    python scripts/xu_leader_sim.py --codes 601138,601766 --capital 100000
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd

from tradingagents.xu.datasource import fetch_kline, to_tencent_symbol
from tradingagents.xu.indicators import ema
from tradingagents.xu.service import _cache_dir
from tradingagents.xu.xu_rules import analyze

POS_MAP = {"粉红": 1.0, "粉绿": 0.6, "蓝红": 0.4, "蓝绿": 0.0}
def pos_text(p: float) -> str:
    """仓位数值 → 中文（1.0=满仓、0.8=8成、0=空仓）。"""
    return "空仓" if p <= 0 else ("满仓" if p >= 1.0 else f"{round(p * 10)}成")


def market_state_series(idx: pd.DataFrame) -> dict[str, dict]:
    """上证指数多空通道 → 每日 {长线状态, 短线状态, 课程四象限仓位}（单次前向遍历，因果）。"""
    c = idx["close"].to_numpy(float)
    h = idx["high"].to_numpy(float)
    l = idx["low"].to_numpy(float)
    u25, l25 = ema(h, 25), ema(l, 25)
    u90, l90 = ema(h, 90), ema(l, 90)
    long_s = short_s = None
    out: dict[str, dict] = {}
    for i in range(len(c)):
        if c[i] > u90[i]:
            long_s = "粉"
        elif c[i] < l90[i]:
            long_s = "蓝"
        if c[i] > u25[i]:
            short_s = "红"
        elif c[i] < l25[i]:
            short_s = "绿"
        key = (long_s or "") + (short_s or "")
        out[str(idx["date"].iloc[i])[:10]] = {
            "long": long_s, "short": short_s, "course": POS_MAP.get(key, 0.0),
        }
    return out


def live_position_series(idx: pd.DataFrame, days: list[str]) -> dict[str, float]:
    """徐老师实盘口径（用 6-9 月操作记录校准后的参数）：

    仓位 = 4 成底仓 + 短红×4 成 + 长粉×2 成，范围 [4 成, 10 成]。
    （校准：scripts/xu_calibrate_live.py —— 16 个锚点中 10 个完全吻合，MAE 0.74 成；
      未建模：分钟级结构买点（7/09 加6成、8/19 减2成）——需要分钟数据。）
    """
    states = market_state_series(idx)
    out: dict[str, float] = {}
    for day in days:
        st = states.get(day)
        if not st:
            out[day] = 0.4
            continue
        pos = 4.0 + (4.0 if st["short"] == "红" else 0.0) + (2.0 if st["long"] == "粉" else 0.0)
        out[day] = min(10.0, max(4.0, pos)) / 10.0
    return out


def stock_signal_series(df: pd.DataFrame, days: list[str], name: str) -> tuple[dict[str, float], list[dict]]:
    """个股徐氏规则链 → 每日信号仓位（0/0.5/1.0）与事件日志。"""
    sig: float | None = None
    top_line = bottom_line = None
    prev: dict | None = None
    out: dict[str, float] = {}
    events: list[dict] = []
    for day in days:
        sub = df[df["date"] <= day]
        if not len(sub):
            out[day] = 0.0
            continue
        r = analyze(sub.reset_index(drop=True), name)
        ch, b, t = r["channel"], r["bottom"], r["top"]
        close = float(r["close"])
        pa9 = t["status"] == "dunhua" and r["td_top"] >= 9
        if sig is None:
            sig = 1.0 if ch["position"] != "空仓" else 0.0
        act, new_sig = None, sig
        if sig > 0:
            if b["status"] in ("70", "100") and b.get("correction_line") is not None:
                bottom_line = float(b["correction_line"])
            if t["status"] == "100" and not t.get("corrected"):
                act, new_sig = "卖出（顶部结构100%）", 0.0
                top_line = t.get("correction_line")
            elif bottom_line is not None and close < bottom_line:
                act, new_sig = "卖出（跌破底部纠错线）", 0.0
                bottom_line = None
            elif prev and prev["short"] == "红" and ch["short"]["state"] == "绿":
                act, new_sig = "卖出（跌破短期趋势）", 0.0
            elif pa9 and not (prev and prev["pa9"]):
                act, new_sig = "减仓一半（钝化加9）", max(0.0, sig * 0.5)
        else:
            if top_line is not None and close > top_line:
                act, new_sig = "买回（顶部结构纠错）", 1.0
                top_line = None
            elif b["status"] == "100" and not b.get("corrected") and not (prev and prev["b_status"] == "100"):
                act, new_sig = "买入（底部结构100%）", 1.0
            elif prev and prev["short"] == "绿" and ch["short"]["state"] == "红":
                act, new_sig = "买入（站上短期趋势）", 1.0
        if act:
            events.append({"date": day, "name": name, "action": act, "price": round(close, 2),
                           "sig_before": sig, "sig_after": new_sig})
        sig = new_sig
        out[day] = sig
        prev = {"short": ch["short"]["state"], "b_status": b["status"], "pa9": pa9}
    return out, events


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--codes", default="601138,601766", help="股票代码（逗号分隔，默认 工业富联+中国中车）")
    ap.add_argument("--capital", type=float, default=100000.0)
    ap.add_argument("--start", default="2026-03-02")
    ap.add_argument("--end", default="", help="结束日（默认最新）")
    ap.add_argument("--pos-mode", choices=["course", "live"], default="course",
                    help="大盘仓位口径：course=课程四象限（0/4/6/10成）；live=徐老师实盘近似（4成底仓+短红+2+长粉+2+结构+2）")
    args = ap.parse_args()

    codes = [c.strip().zfill(6) for c in args.codes.split(",") if c.strip()]
    idx = fetch_kline("sh000001", "day", 800)
    states = market_state_series(idx)
    days = [d for d in states if d >= args.start and (not args.end or d <= args.end)]
    pos_series = ({d: v["course"] for d, v in states.items()} if args.pos_mode == "course"
                  else live_position_series(idx, days))
    print(f"大盘仓位口径：{'课程四象限' if args.pos_mode == 'course' else '徐老师实盘近似'}")
    print(f"模拟区间 {days[0]} ~ {days[-1]}（{len(days)} 个交易日）| 本金 {args.capital:,.0f} 元 | 标的 {len(codes)} 只")

    names, closes, signals, all_events = {}, {}, {}, []
    for code in codes:
        df = fetch_kline(to_tencent_symbol(code), "day", 800)
        sub = df[df["date"] <= days[-1]].reset_index(drop=True)
        name = code
        try:
            from tradingagents.xu.datasource import fetch_quotes
            name = fetch_quotes([to_tencent_symbol(code)]).get(to_tencent_symbol(code), {}).get("name", code)
        except Exception:  # noqa: BLE001
            pass
        names[code] = name
        closes[code] = {str(d)[:10]: float(c) for d, c in zip(sub["date"], sub["close"])}
        signals[code], ev = stock_signal_series(sub, days, name)
        all_events += ev
        print(f"  {name}({code})：规则事件 {len(ev)} 笔 | 起始信号仓位 {signals[code][days[0]]}")

    # ── 主模拟：大盘仓位 × 个股规则链 ──
    cash = args.capital
    shares = {c: 0 for c in codes}
    prev_targets = {c: -1.0 for c in codes}
    trades, equity_log = [], []
    prev_pos_std = None
    for day in days:
        px = {c: closes[c].get(day) or closes[c].get(max(d for d in closes[c] if d <= day)) for c in codes}
        eq = cash + sum(shares[c] * px[c] for c in codes)
        pos_std = pos_series[day]
        targets = {c: pos_std / len(codes) * signals[c][day] for c in codes}
        if pos_std != prev_pos_std or targets != prev_targets:
            # 先卖后买，按收盘价调仓到目标
            for c in codes:
                tw = targets[c]
                cur_val = shares[c] * px[c]
                want_val = tw * eq
                delta = want_val - cur_val
                if abs(delta) < eq * 0.005:
                    continue
                lots = int(abs(delta) / px[c] / 100)
                if lots <= 0:
                    continue
                if delta < 0:
                    qty = min(lots * 100, shares[c])
                    cash += qty * px[c]
                    shares[c] -= qty
                    trades.append({"date": day, "name": names[c], "action": "卖出", "price": px[c],
                                   "qty": qty, "amount": round(qty * px[c], 2),
                                   "reason": f"调仓（大盘{pos_text(pos_std)}·信号{signals[c][day]:.1f}）"})
                else:
                    qty = lots * 100
                    cost = qty * px[c]
                    if cost > cash:
                        qty = int(cash / px[c] / 100) * 100
                        cost = qty * px[c]
                    if qty > 0:
                        cash -= cost
                        shares[c] += qty
                        trades.append({"date": day, "name": names[c], "action": "买入", "price": px[c],
                                       "qty": qty, "amount": round(cost, 2),
                                       "reason": f"调仓（大盘{pos_text(pos_std)}·信号{signals[c][day]:.1f}）"})
            prev_targets = dict(targets)
            prev_pos_std = pos_std
        eq = cash + sum(shares[c] * px[c] for c in codes)
        equity_log.append({"date": day, "equity": round(eq, 2), "cash": round(cash, 2),
                           "pos_std": pos_text(pos_std),
                           "holdings": "、".join(f"{names[c]}×{shares[c]}" for c in codes if shares[c]) or "空仓"})

    # ── 基准 ──
    eq_main = equity_log[-1]["equity"]
    px0 = {c: closes[c][days[0]] for c in codes}
    pxT = {c: closes[c][days[-1]] for c in codes}
    bh = sum(args.capital / len(codes) / px0[c] * pxT[c] for c in codes)  # 满仓持有
    # 按大盘仓位机械持有（不做个股规则）
    cash2, sh2 = args.capital, {c: 0 for c in codes}
    for day in days:
        px = {c: closes[c].get(day, px0[c]) for c in codes}
        eq2 = cash2 + sum(sh2[c] * px[c] for c in codes)
        std = pos_series[day]
        for c in codes:
            want = std / len(codes) * eq2
            cur = sh2[c] * px[c]
            if abs(want - cur) > eq2 * 0.005:
                lots = int(abs(want - cur) / px[c] / 100)
                if lots:
                    if want < cur:
                        q = min(lots * 100, sh2[c]); cash2 += q * px[c]; sh2[c] -= q
                    else:
                        q = lots * 100
                        if q * px[c] > cash2: q = int(cash2 / px[c] / 100) * 100
                        cash2 -= q * px[c]; sh2[c] += q
    eq_mech = cash2 + sum(sh2[c] * closes[c][days[-1]] for c in codes)

    # ── 输出过程 ──
    print("\n=== 大盘仓位变化 ===")
    last = None
    for e in equity_log:
        if e["pos_std"] != last:
            print(f"  {e['date']}  大盘仓位 → {e['pos_std']}")
            last = e["pos_std"]
    print("\n=== 个股规则事件 ===")
    for e in all_events:
        print(f"  {e['date']}  {e['name']}  {e['action']} @ {e['price']}（信号 {e['sig_before']:.1f} → {e['sig_after']:.1f}）")
    print("\n=== 交易明细 ===")
    for t in trades:
        print(f"  {t['date']}  {t['name']}  {t['action']} {t['qty']}股 @ {t['price']} = {t['amount']:,.0f} 元 | {t['reason']}")
    print("\n=== 权益（每 5 个交易日）===")
    for e in equity_log[::5] + [equity_log[-1]]:
        print(f"  {e['date']}  总资产 {e['equity']:>10,.0f} ｜ 现金 {e['cash']:>9,.0f} ｜ {e['pos_std']:4s} ｜ {e['holdings']}")
    print("\n=== 结果 ===")
    print(f"  主模拟（大盘仓位 × 规则链）：{eq_main:,.0f} 元（{(eq_main/args.capital-1)*100:+.2f}%）")
    print(f"  基准A 满仓持有{len(codes)}只（等权）  ：{bh:,.0f} 元（{(bh/args.capital-1)*100:+.2f}%）")
    print(f"  基准B 按大盘仓位机械持有  ：{eq_mech:,.0f} 元（{(eq_mech/args.capital-1)*100:+.2f}%）")
    print(f"  交易笔数：{len(trades)} 笔")


if __name__ == "__main__":
    main()
