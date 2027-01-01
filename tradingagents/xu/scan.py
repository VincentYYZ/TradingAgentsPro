# -*- coding: utf-8 -*-
"""扫描模块：申万行业成分 → 批量拉K线 → 徐氏结构分析 → 汇总/买点扫描/回测。

移植自 xu-agent（`xuagent/scan.py`），并补充：
- `scan_universe(asof=...)`：回测截止日（K线先截断再分析）
- `forward_test` / `fwd_display`：回测观察（截止日后 N 个交易日收益/区间/之后状态/纠错）
- `simulate_rules` / `sim_display`：规则模拟（结构买卖 → 纠错 → 趋势离场 → 钝化加9减仓）
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from .datasource import batch_klines, completed_days, cut_asof, estimate_kline_count, fetch_stock_list, to_tencent_symbol
from .sectors import load_sw_cache
from .xu_rules import active_structure, analyze, display_status, dunhua_nine, summarize_row

STATUS_ORDER = {"100": 0, "70": 1, "dunhua": 2, "invalid": 3, "idle": 4, "none": 5}
STATUS_TEXT = {"100": "100%", "70": "70%", "dunhua": "钝化", "invalid": "失效", "idle": "未触发", "none": "—", "corrected": "已纠错"}


def build_universe(cfg: dict, cache_dir: Path, industry: str | None = None,
                   top_n: int | None = None, force_list: bool = False) -> pd.DataFrame:
    """构造候选池：全市场列表 + 申万行业过滤 + 风控过滤 + 市值排序。"""
    cache_dir = Path(cache_dir)
    lst = fetch_stock_list(cache_dir, force=force_list)
    if lst is None or not len(lst):
        return pd.DataFrame()
    sw = load_sw_cache(cache_dir)
    lst = lst.copy()
    lst["industry"] = lst["code"].map(sw)
    if industry:
        lst = lst[lst["industry"] == industry]

    scan_cfg = cfg.get("scan", {})
    if scan_cfg.get("exclude_st", True):
        lst = lst[~lst["name"].astype(str).str.contains("ST|退", na=False)]
    if scan_cfg.get("exclude_star", True):
        lst = lst[~lst["code"].str.startswith("688")]
    if scan_cfg.get("exclude_bj", True):
        lst = lst[~lst["code"].str.startswith(("8", "4", "9"))]
    lst = lst[lst["code"].str.startswith(("60", "00", "30"))]
    min_cap = scan_cfg.get("min_mktcap_yi", 30) * 1e8
    lst = lst[lst["mktcap"] >= min_cap]
    lst = lst[lst["price"] >= scan_cfg.get("min_price", 2.0)]
    lst = lst.sort_values("mktcap", ascending=False)
    if top_n:
        lst = lst.head(top_n)
    return lst.reset_index(drop=True)


def scan_universe(universe: pd.DataFrame, cfg: dict, cache_dir: Path,
                  asof: str | None = None, fwd_days: int = 0, simulate: bool = False,
                  sim_horizon: int = 60, progress_cb=None) -> list[dict]:
    """对候选池批量分析，返回 analyze 结果列表（含 code/name/mktcap）。

    asof：回测截止日（K线截断后再分析）；fwd_days：截止日后 N 日回测观察；
    simulate：附加规则模拟（窗口 sim_horizon）。
    """
    data_cfg = cfg.get("data", {})
    count = data_cfg.get("kline_count", 320)
    hours = data_cfg.get("kline_cache_hours", 6)
    workers = data_cfg.get("fetch_workers", 10)
    min_bars = cfg.get("scan", {}).get("min_kline_bars", 120)
    if asof:
        count = estimate_kline_count(asof, count)

    symbols = [to_tencent_symbol(c) for c in universe["code"]]
    klines = batch_klines(symbols, Path(cache_dir) / "kline", "day", count, hours, workers,
                          progress_cb, min_rows=count if asof else min_bars, qfq=True)

    results = []
    for _, row in universe.iterrows():
        sym = to_tencent_symbol(row["code"])
        df = klines.get(sym)
        if df is None or len(df) < min_bars:
            continue
        df = completed_days(df)
        sub = cut_asof(df, asof) if asof else df
        if sub is None or len(sub) < min_bars:
            continue
        try:
            res = analyze(sub.tail(data_cfg.get("kline_count", 320)), row["name"], row["code"])
        except Exception:  # noqa: BLE001
            continue
        res["mktcap"] = row.get("mktcap")
        res["industry"] = row.get("industry")
        if fwd_days:
            res["fwd"] = forward_test(sub, df, res, fwd_days)
        if simulate:
            res["sim"] = simulate_rules(df, len(sub) - 1, horizon=sim_horizon)
        results.append(res)
    return results


# ---------------------------------------------------------------- 回测观察（fwd_days）
def forward_test(df_asof: pd.DataFrame, df_full: pd.DataFrame, res: dict, fwd_days: int) -> dict:
    """回测观察：截止日后 N 个交易日的收益 / 区间 / 之后那天的结构状态 / 是否触发纠错线。"""
    n = int(fwd_days or 0)
    out = {"days": n, "bars": 0, "pct": None, "asof_end": None, "status": None,
           "status_label": None, "top_status": None, "high": None, "low": None, "corrected": None}
    if n <= 0 or df_full is None or df_asof is None or not len(df_asof) or not len(df_full):
        return out
    full = df_full.reset_index(drop=True)
    dates = full["date"].to_numpy()
    last = df_asof["date"].iloc[-1]
    pos = int(np.searchsorted(dates, np.datetime64(pd.Timestamp(last)), side="right")) - 1
    if pos < 0 or str(dates[pos])[:10] != str(pd.Timestamp(last))[:10]:
        pos = len(df_asof) - 1
    end = min(len(full) - 1, pos + n)
    bars = end - pos
    out["bars"] = bars
    if bars <= 0:
        return out
    c0 = float(full["close"].iloc[pos])
    c1 = float(full["close"].iloc[end])
    out["pct"] = round(c1 / c0 - 1, 4) if c0 else None
    out["asof_end"] = str(dates[end])[:10]
    seg = full.iloc[pos + 1 : end + 1]
    out["high"] = round(float(seg["close"].max()), 2)
    out["low"] = round(float(seg["close"].min()), 2)
    try:
        r2 = analyze(full.iloc[: end + 1].tail(320), res.get("name", ""), res.get("code", ""))
        out["status"] = display_status(r2["bottom"])
        out["status_label"] = r2["bottom"]["label"]
        out["top_status"] = display_status(r2["top"])
    except Exception:  # noqa: BLE001
        pass
    line = (res.get("bottom") or {}).get("correction_line")
    if line is not None:
        out["corrected"] = bool((seg["close"] < float(line)).any())
    return out


def fwd_display(fwd: dict | None) -> tuple[str, str]:
    """回测列文案 + 悬停详情。"""
    if not fwd or fwd.get("pct") is None:
        return "—", "回测观察：数据不足"
    st = STATUS_TEXT.get(fwd.get("status"), fwd.get("status") or "—")
    cell = f"{fwd['pct'] * 100:+.2f}%｜{st}"
    detail = (
        f"回测观察 {fwd.get('days')} 日（实际 {fwd.get('bars')} 根）：收益 {fwd['pct'] * 100:+.2f}%"
        f"（期间最高收盘 {fwd.get('high')} / 最低收盘 {fwd.get('low')}）"
        f"；之后结构：{fwd.get('status_label') or st}"
        f"（顶部 {STATUS_TEXT.get(fwd.get('top_status'), '—')}）"
    )
    if fwd.get("corrected"):
        detail += "；⚠ 期间收盘跌破纠错线"
    return cell, detail


# ---------------------------------------------------------------- 规则模拟（simulate）
SIM_BUY_COST = 0.0003
SIM_SELL_COST = 0.0008
SIM_TRIAL_WEIGHT = 0.2


@dataclass
class _SimAccount:
    target: float
    cash: float
    shares: float
    ops: list[dict] = field(default_factory=list)
    peak: float = 1.0
    max_drawdown: float = 0.0
    turnover: float = 0.0

    def value(self, price: float) -> float:
        return self.cash + self.shares * price

    def fill(self, target: float, reason: str, signal_date: str, date: str,
             price: float, locked_direction: int) -> None:
        if target == self.target:
            return
        equity = self.value(price)
        invested = self.shares * price
        diff = target * equity - invested
        if (diff > 0 and locked_direction > 0) or (diff < 0 and locked_direction < 0):
            return
        rate = SIM_BUY_COST if diff > 0 else SIM_SELL_COST
        # Solve for the requested weight using equity after fees.
        trade = diff / (1 + target * rate if diff > 0 else 1 - target * rate)
        self.target = target
        if abs(trade) < 1e-12:
            return
        fee = abs(trade) * rate
        self.cash -= trade + fee
        self.shares = (invested + trade) / price
        self.turnover += abs(trade) / equity
        action = ("买入" if invested < 1e-12 else "加仓") if trade > 0 else ("卖出" if not target else "减仓")
        self.ops.append({
            "date": date, "signal_date": signal_date, "action": action, "reason": reason,
            "price": round(price, 4), "pos_before": invested / equity, "pos_after": target,
        })

    def mark(self, value: float) -> None:
        self.peak = max(self.peak, value)
        self.max_drawdown = max(self.max_drawdown, 1 - value / self.peak)


def simulate_rules(df: pd.DataFrame, start_idx: int, horizon: int = 60) -> dict | None:
    """逐股比较趋势＋结构、纯趋势和全仓持有；收盘决策，下一根可成交日线开盘执行。"""
    full = df.reset_index(drop=True)
    n = len(full)
    start = int(max(0, min(int(start_idx), n - 1)))
    end = min(n - 1, start + int(max(0, horizon)))
    if end <= start:
        return None
    ohlcv = full[["open", "high", "low", "close", "volume"]].to_numpy(float)
    valid = (np.isfinite(ohlcv) & (ohlcv > 0)).all(axis=1)
    dates = full["date"].to_numpy()
    if not valid[start] or not valid[start + 1:end + 1].any():
        return None
    start_close = float(ohlcv[start, 3])

    def signal(i: int) -> dict:
        return analyze(full.iloc[:i + 1].loc[valid[:i + 1]].tail(320), "", "")

    base = signal(start)
    if base["channel"]["position_pct"] is None:
        return None
    weight = float(base["channel"]["position_pct"])
    strategy = _SimAccount(weight, 1 - weight, weight / start_close)
    trend = _SimAccount(weight, 1 - weight, weight / start_close)
    holding = _SimAccount(1.0, 0.0, 1 / start_close)
    previous_weight = weight
    previous_bottom = previous_top = False
    overlay = None

    def targets(r: dict) -> tuple[float, float, str]:
        nonlocal previous_weight, previous_bottom, previous_top, overlay
        ch, bottom, top = r["channel"], r["bottom"], r["top"]
        baseline = float(ch["position_pct"])
        bottom_ok, top_ok = active_structure(bottom), active_structure(top)
        new_bottom = (bottom_ok and not previous_bottom and bottom.get("event", "形成") == "形成")
        new_top = (top_ok and not previous_top and top.get("event", "形成") == "形成")
        new_bottom |= dunhua_nine(bottom, r.get("td_bottom", 0))
        new_top |= dunhua_nine(top, r.get("td_top", 0))
        # 截止日可能同时保留上一波的反向结构，按较新的事件初始化。
        if new_bottom and new_top:
            def event_date(s: dict) -> str:
                return s.get("golden_date") or s.get("turn_date") or r.get("asof", "")
            new_top = event_date(top) >= event_date(bottom)
            new_bottom = not new_top

        reason = "趋势基准仓位变化"
        if overlay:
            side = r[overlay]
            if not active_structure(side) and display_status(side) != "dunhua":
                overlay = None
                reason = "结构纠错或钝化消失：回到趋势基准"
            elif display_status(side) == "dunhua" and (
                baseline != previous_weight or (previous_top if overlay == "top" else previous_bottom)
            ):
                # 结构退回普通钝化，不得沿用旧的结构信号。
                overlay = None
                reason = "趋势变化或结构退回钝化：回到趋势基准"
        if new_top:
            overlay = "top"
        elif new_bottom:
            overlay = "bottom"
        if overlay == "bottom" and ch["short"]["state"] != "绿":
            overlay = None
        target = baseline
        if overlay:
            status = display_status(r[overlay])
            signal_name = "钝化加9" if status == "dunhua" else f"结构{status}%"
            if overlay == "top":
                target, reason = baseline * 0.5, f"顶部{signal_name}：基准仓位减半"
            else:
                target = min(1.0, baseline + SIM_TRIAL_WEIGHT)
                reason = f"底部{signal_name}：短线未过趋势，额外试仓20个百分点"
        previous_weight, previous_bottom, previous_top = baseline, bottom_ok, top_ok
        return baseline, target, reason

    baseline, target, reason = targets(base)
    signal_dates = [str(dates[start])[:10]] * 2
    last_close = start_close
    for i in range(start + 1, end + 1):
        if not valid[i]:
            continue
        price, high, low, close, _ = map(float, ohlcv[i])
        date = str(dates[i])[:10]
        # Daily bars cannot confirm queue fills; block the adverse side on one-price moves.
        locked = int(np.sign(price - last_close)) if np.isclose(high, low, rtol=0, atol=1e-8) else 0
        trend.fill(baseline, "趋势基准仓位变化", signal_dates[0], date, price, locked)
        strategy.fill(target, reason, signal_dates[1], date, price, locked)
        last_close = close
        for account in (strategy, trend, holding):
            account.mark(account.value(close))
        if i < end:
            current = signal(i)
            if current["channel"]["position_pct"] is None:
                return None
            next_baseline, next_target, next_reason = targets(current)
            if next_baseline != baseline:
                signal_dates[0] = date
            if next_target != target:
                signal_dates[1], reason = date, next_reason
            baseline, target = next_baseline, next_target

    return {
        "bars": end - start, "start_holding": weight > 0, "start_pos": weight,
        "ops": strategy.ops, "trend_ops": trend.ops,
        "pos": strategy.shares * last_close / strategy.value(last_close),
        "sys_pct": strategy.value(last_close) - 1.0, "trend_pct": trend.value(last_close) - 1.0,
        "bh_pct": holding.value(last_close) - 1.0,
        "sys_drawdown": strategy.max_drawdown, "trend_drawdown": trend.max_drawdown,
        "bh_drawdown": holding.max_drawdown,
        "sys_turnover": strategy.turnover, "trend_turnover": trend.turnover,
        "start_date": str(dates[start])[:10], "end_date": str(dates[end])[:10],
    }


def sim_display(sim: dict | None) -> tuple[str, str]:
    """兼容旧版客户端的模拟列文案。"""
    if not sim:
        return "—", "规则模拟：数据不足"
    cell = f"{sim['sys_pct'] * 100:+.2f}%｜{len(sim['ops'])}笔"
    lines = [f"规则模拟 {sim.get('bars')} 根：系统收益 {sim['sys_pct'] * 100:+.2f}%"
             f"｜纯趋势 {sim['trend_pct'] * 100:+.2f}%｜机械持有 {sim['bh_pct'] * 100:+.2f}%",
             f"期末仓位：{sim.get('pos', 0) * 100:.0f}%"]
    for op in sim.get("ops", [])[:12]:
        lines.append(f"{op['date']} {op['action']} @ {op['price']}（{op['reason']}）")
    if len(sim.get("ops", [])) > 12:
        lines.append(f"…… 共 {len(sim['ops'])} 笔")
    return cell, "\n".join(lines)


# ---------------------------------------------------------------- 汇总
def results_to_df(results: list[dict]) -> pd.DataFrame:
    rows = []
    for r in results:
        row = summarize_row(r)
        row["市值(亿)"] = round(r.get("mktcap", 0) / 1e8, 0) if r.get("mktcap") else None
        row["板块"] = r.get("industry", "")
        rows.append(row)
    df = pd.DataFrame(rows)
    if len(df):
        df["_s"] = df["状态"].str.startswith("★").map({True: 0, False: 1})
        df = df.sort_values(["_s", "涨跌%"], ascending=[True, False]).drop(columns="_s")
    return df


def sector_summary(results: list[dict]) -> pd.DataFrame:
    """行业级汇总：各状态的股票数 + 领涨领跌。"""
    if not results:
        return pd.DataFrame()
    df = pd.DataFrame([{
        "industry": r.get("industry", ""),
        "status": display_status(r["bottom"]),
        "verdict": r["verdict"],
        "pct": r["pct"],
        "name": r["name"],
        "code": r["code"],
    } for r in results])
    rows = []
    for ind, g in df.groupby("industry"):
        cnt = g["status"].value_counts().to_dict()
        rows.append({
            "板块": ind,
            "总数": len(g),
            "★100%": cnt.get("100", 0),
            "70%": cnt.get("70", 0),
            "钝化": cnt.get("dunhua", 0),
            "未触发": cnt.get("idle", 0),
            "失效": cnt.get("invalid", 0),
            "领涨": f"{g.loc[g['pct'].idxmax(), 'name']}({g['pct'].max():+.1f}%)" if len(g) else "",
        })
    return pd.DataFrame(rows).sort_values(["★100%", "70%", "钝化"], ascending=False)


def scan_all_sectors(cfg: dict, cache_dir: Path, industries: list[str] | None = None,
                     top_n: int | None = None, progress_cb=None) -> tuple[pd.DataFrame, list[dict]]:
    """全部（或指定）申万行业的快速扫描：每行业取市值前 N，返回 (行业汇总, 全部结果)。"""
    from .sectors import SW_L1_LIST

    industries = industries or SW_L1_LIST
    top_n = top_n or cfg.get("scan", {}).get("quick_top_n", 40)
    all_results: list[dict] = []
    for ind in industries:
        uni = build_universe(cfg, cache_dir, industry=ind, top_n=top_n)
        if uni.empty:
            continue
        res = scan_universe(uni, cfg, cache_dir, progress_cb=progress_cb)
        all_results.extend(res)
    return sector_summary(all_results), all_results
