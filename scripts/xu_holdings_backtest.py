# -*- coding: utf-8 -*-
"""持仓分批回测：从指定起点起每 N 个交易日取一个回测点，对「过趋势」的持仓做
「回测观察（N 日机械持有）」+「规则模拟（按规则链操作）」，汇总成表格/CSV。

用法：
    python scripts/xu_holdings_backtest.py --windows 1        # 先测试第一个回测点
    python scripts/xu_holdings_backtest.py                    # 从 2026-03 起每 10 个交易日全跑
    python scripts/xu_holdings_backtest.py --start 2026-03-01 --step 10 --fwd 10 --csv out.csv

口径：
    - 回测点：交易日历上从 --start 起每 --step 个交易日取一个（asof）；
    - 只汇总「过趋势」的股票（当日短线通道为红 = 已过短期趋势）；
    - 回测观察：asof 收盘买入，持有 --fwd 个交易日（收盘卖）；
    - 规则模拟：从 asof 出发逐日按规则链（结构买卖 → 纠错 → 趋势离场 → 钝化加9减仓）操作，
      窗口 = --sim-horizon（默认与 --fwd 相同，便于与机械持有对比）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import pandas as pd

from tradingagents.xu.datasource import batch_klines, completed_days, fetch_kline, fetch_stock_list, to_tencent_symbol
from tradingagents.xu.scan import forward_test, fwd_display, sim_display, simulate_rules
from tradingagents.xu.sectors import load_sw_cache
from tradingagents.xu.service import _cache_dir, get_config, resolve_token, saved_portfolio
from tradingagents.xu.xu_rules import analyze, display_status

STATUS_TEXT = {"100": "100%", "70": "70%", "dunhua": "钝化", "invalid": "失效", "idle": "未触发", "none": "—"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2026-03-01", help="回测起点（默认 2026-03-01）")
    ap.add_argument("--step", type=int, default=10, help="每 N 个交易日取一个回测点（默认 10）")
    ap.add_argument("--fwd", type=int, default=10, help="回测观察天数（默认 10）")
    ap.add_argument("--sim-horizon", type=int, default=0, help="规则模拟窗口（默认与 --fwd 相同）")
    ap.add_argument("--windows", type=int, default=0, help="只跑前 N 个回测点（0=全部）")
    ap.add_argument("--min-bars", type=int, default=120)
    ap.add_argument("--show", type=int, default=0, help="每个回测点打印前 N 行（0=全部）")
    ap.add_argument("--csv", default="data_cache_xu/holdings_backtest.csv")
    args = ap.parse_args()
    sim_horizon = args.sim_horizon or args.fwd

    cfg = get_config()
    cache = _cache_dir()

    # 持仓清单（代码/名称 → 6 位代码）
    lst = fetch_stock_list(cache)
    name_map = {str(n).strip(): str(c).zfill(6) for c, n in zip(lst["code"], lst["name"])}
    code_name = {str(c).zfill(6): str(n).strip() for c, n in zip(lst["code"], lst["name"])}
    codes: list[str] = []
    for t in saved_portfolio()["tokens"]:
        c = resolve_token(t, name_map)
        if c and c not in codes:
            codes.append(c)
    sw = load_sw_cache(cache)
    print(f"持仓 {len(codes)} 只 | 起 {args.start} | 每 {args.step} 个交易日一个回测点 | "
          f"观察 {args.fwd} 日 | 模拟窗口 {sim_horizon} 根", flush=True)

    klines = batch_klines([to_tencent_symbol(c) for c in codes], cache / "kline", "day",
                          cfg["data"].get("kline_count", 320), cfg["data"].get("kline_cache_hours", 6),
                          cfg["data"].get("fetch_workers", 10), qfq=True)
    klines = {sym: completed_days(df) for sym, df in klines.items() if df is not None}

    calendar = [str(d)[:10] for d in completed_days(fetch_kline("sh000001", "day", 800))["date"]]
    points = [d for d in calendar if d >= args.start][::args.step]
    if args.windows:
        points = points[:args.windows]
    print(f"回测点 {len(points)} 个：{'、'.join(points)}\n", flush=True)

    rows: list[dict] = []
    for pi, asof in enumerate(points, 1):
        hits = 0
        for code in codes:
            df = klines.get(to_tencent_symbol(code))
            if df is None or len(df) < args.min_bars:
                continue
            dates = df["date"].to_numpy()
            pos = int(np.searchsorted(dates, np.datetime64(asof), side="right")) - 1
            if pos + 1 < args.min_bars or str(dates[pos])[:10] != asof:
                continue
            df_full = df.reset_index(drop=True)
            res = analyze(df_full.iloc[: pos + 1].tail(320), code_name.get(code, code), code)
            ch = res["channel"]
            if ch["short"]["state"] != "红":  # 只汇总"过趋势"的
                continue
            hits += 1
            fwd = forward_test(df_full.iloc[: pos + 1].reset_index(drop=True), df_full, res, args.fwd)
            fwd_cell, fwd_detail = fwd_display(fwd)
            sim = simulate_rules(df_full, pos, horizon=sim_horizon)
            sim_cell, sim_detail = sim_display(sim)
            b = res["bottom"]
            rows.append({
                "回测点": asof,
                "代码": code, "名称": res["name"], "行业": sw.get(code),
                "现价": res["close"], "涨跌%": res["pct"],
                "底部结构": STATUS_TEXT.get(display_status(b), "已纠错"),
                "顶部结构": STATUS_TEXT.get(display_status(res["top"]), "已纠错"),
                "趋势": f"{ch['long']['state']}+{ch['short']['state']}",
                "仓位": ch["position"],
                "纠错线": b.get("correction_line"),
                "九转": res.get("td_text"),
                "建议": res.get("advice"),
                f"回测{args.fwd}日": fwd_cell, "回测详情": fwd_detail,
                f"模拟{sim_horizon}日": sim_cell, "模拟详情": sim_detail,
                "_fwd": fwd["pct"], "_sim": sim["sys_pct"] if sim else None,
            })
        print(f"[{pi}/{len(points)}] 回测点 {asof}：过趋势 {hits} 只", flush=True)

    if not rows:
        print("没有数据")
        return
    df_out = pd.DataFrame(rows).sort_values(["回测点", "_fwd"], ascending=[True, False])
    out = Path(args.csv)
    out.parent.mkdir(parents=True, exist_ok=True)
    df_out.drop(columns=["_fwd", "_sim"]).to_csv(out, index=False, encoding="utf-8-sig")
    print(f"\n已写出 CSV：{out}（{len(df_out)} 行）")

    # 打印汇总
    for asof, grp in df_out.groupby("回测点", sort=True):
        fwd_mean = grp["_fwd"].mean() * 100
        sim_mean = grp["_sim"].mean() * 100
        win = ((grp["_fwd"] > 0).mean()) * 100
        print(f"\n=== {asof} · 过趋势 {len(grp)} 只 | 回测{args.fwd}日均值 {fwd_mean:+.2f}% "
              f"（胜率 {win:.0f}%）| 模拟均值 {sim_mean:+.2f}% ===")
        show = grp if not args.show else grp.head(args.show)
        print(f"  {'代码':6s} {'名称':8s} {'行业':6s} {'趋势':5s} {'仓位':4s} {'结构':5s} "
              f"{'回测':>16s} {'模拟':>16s}")
        for _, r in show.iterrows():
            print(f"  {r['代码']:6s} {str(r['名称'])[:8]:8s} {str(r['行业'] or '—')[:6]:6s} "
                  f"{r['趋势']:5s} {str(r['仓位']):4s} {str(r['底部结构']):5s} "
                  f"{str(r[f'回测{args.fwd}日']):>16s} {str(r[f'模拟{sim_horizon}日']):>16s}")


if __name__ == "__main__":
    main()
