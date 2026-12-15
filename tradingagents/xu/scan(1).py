# -*- coding: utf-8 -*-
"""扫描模块：申万行业成分 → 批量拉K线 → 徐氏结构分析 → 汇总/买点扫描。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from .datasource import batch_klines, cut_asof, estimate_kline_count, fetch_stock_list, to_tencent_symbol
from .sectors import load_sw_cache
from .xu_rules import analyze, summarize_row

STATUS_ORDER = {"100": 0, "70": 1, "dunhua": 2, "invalid": 3, "idle": 4, "none": 5}


def build_universe(cfg: dict, cache_dir: Path, industry: str | None = None,
                   top_n: int | None = None, force_list: bool = False) -> pd.DataFrame:
    """构造候选池：全市场列表 + 申万行业过滤 + 风控过滤 + 市值排序。"""
    cache_dir = Path(cache_dir)
    lst = fetch_stock_list(cache_dir, force=force_list)
    sw = load_sw_cache(cache_dir)
    lst = lst.copy()
    lst["industry"] = lst["code"].map(sw)
    if industry:
        lst = lst[lst["industry"] == industry]

    scan_cfg = cfg["scan"]
    if scan_cfg.get("exclude_st", True):
        lst = lst[~lst["name"].str.contains("ST|退", na=False)]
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


def forward_test(df: pd.DataFrame, df_full: pd.DataFrame, res: dict, fwd_days: int) -> dict:
    """截止日之后 N 个交易日的表现：收益 / 区间最高最低 / 之后那天的结构状态 / 是否触发纠错。"""
    fut = df_full[df_full["date"] > df["date"].iloc[-1]].head(fwd_days).reset_index(drop=True)
    if fut.empty:
        return {"days": fwd_days, "bars": 0}
    c0 = float(df["close"].iloc[-1])
    out = {
        "days": fwd_days,
        "bars": int(len(fut)),
        "pct": round(float(fut["close"].iloc[-1]) / c0 - 1, 4),
        "max": round(float(fut["close"].max()) / c0 - 1, 4),
        "min": round(float(fut["close"].min()) / c0 - 1, 4),
        "asof_end": str(fut["date"].iloc[-1])[:10],
        "status": None, "corrected": None, "correction_date": None,
    }
    corr = (res.get("bottom") or {}).get("correction_line")
    if corr is not None:
        hit = fut[fut["close"] < float(corr)]
        out["corrected"] = bool(len(hit))
        if len(hit):
            out["correction_date"] = str(hit["date"].iloc[0])[:10]
    try:
        r2 = analyze(df_full[df_full["date"] <= fut["date"].iloc[-1]].reset_index(drop=True),
                     res.get("name", ""))
        out["status"] = r2["bottom"]["status"]
    except Exception:  # noqa: BLE001
        pass
    return out


def simulate_rules(df_full: pd.DataFrame, cutoff_pos: int, horizon: int = 60) -> dict:
    """按规则链模拟（仓位 0~100%，收盘价成交）：结构买卖 → 纠错 → 趋势离场 → 钝化加9 减仓。

    - 起始仓位：按截止日「仓位标准」——满仓/6成/4成 → 起始满仓（简化）；空仓 → 起始空仓；
    - 卖出（清仓）：① 顶部结构 100%（未纠错）出现；② 持有期间收盘跌破最近一次底部结构纠错线（结构买点失败）；
      ③ 跌破短期趋势（红→绿）；
    - 减仓（×0.5）：**顶部钝化 + 顶9（"钝化加9"）首次出现**（课程：钝化加9是减仓标准）；
    - 买入/补回（→满仓）：① 卖出后收盘创新高越过该次顶部结构纠错线（纠错买回）；② 底部结构 100%（未纠错）新出现；
      ③ 站上短期趋势（绿→红）。
    简化：不做 6成/4成 的中间档；减仓后不自动纠错补回（由后续结构/趋势信号管理）；窗口=截止日后 horizon 根。
    """
    n = len(df_full)
    end = min(cutoff_pos + horizon, n - 1)
    c0 = float(df_full["close"].iloc[cutoff_pos])
    if end <= cutoff_pos:
        return {"ops": [], "sys_pct": 0.0, "bh_pct": 0.0, "bars": 0, "holding": False, "pos": 0.0}

    r0 = analyze(df_full.iloc[: cutoff_pos + 1].reset_index(drop=True), "")
    pos = 1.0 if r0["channel"]["position"] != "空仓" else 0.0
    start_holding = pos > 0
    eq, ops = 1.0, []
    top_line = None      # 触发卖出的顶部结构纠错线（收盘越过即买回）
    bottom_line = None   # 持有期间生效的底部结构纠错线（收盘跌破即卖出）
    prev = {"short": r0["channel"]["short"]["state"], "b_status": r0["bottom"]["status"],
            "pa9": r0["top"]["status"] == "dunhua" and r0["td_top"] >= 9}

    for t in range(cutoff_pos + 1, end + 1):
        close = float(df_full["close"].iloc[t])
        if pos > 0:
            eq *= 1 + pos * (close / float(df_full["close"].iloc[t - 1]) - 1)
        r = analyze(df_full.iloc[: t + 1].reset_index(drop=True), "")
        top, bottom, ch = r["top"], r["bottom"], r["channel"]
        short = ch["short"]["state"]
        pa9 = top["status"] == "dunhua" and r["td_top"] >= 9
        act, new_pos = None, pos
        if pos > 0:
            if bottom["status"] in ("70", "100") and bottom.get("correction_line") is not None:
                bottom_line = float(bottom["correction_line"])
            if top["status"] == "100" and not top.get("corrected"):
                act, new_pos = ("卖出", "顶部结构100%（死叉）"), 0.0
                top_line = top.get("correction_line")
            elif bottom_line is not None and close < bottom_line:
                act, new_pos = ("卖出", "跌破底部结构纠错线（结构买点失败）"), 0.0
                bottom_line = None
            elif prev["short"] == "红" and short == "绿":
                act, new_pos = ("卖出", "跌破短期趋势"), 0.0
            elif pa9 and not prev["pa9"]:
                act, new_pos = ("减仓", "顶部钝化+顶9（钝化加9）"), max(0.0, pos * 0.5)
        if act is None and pos < 1.0:
            if top_line is not None and close > top_line:
                act, new_pos = ("买回", "顶部结构纠错（收盘创新高）"), 1.0
                top_line = None
            elif (bottom["status"] == "100" and not bottom.get("corrected")
                  and prev["b_status"] != "100"):
                act, new_pos = ("买入", "底部结构100%（金叉）"), 1.0
                bottom_line = bottom.get("correction_line")
            elif prev["short"] == "绿" and short == "红":
                act, new_pos = ("买入", "站上短期趋势（过趋势）"), 1.0
        if act:
            pos = new_pos
            if pos > 0:
                bottom_line = bottom.get("correction_line") if bottom["status"] in ("70", "100") else None
            ops.append({"date": str(df_full["date"].iloc[t])[:10], "action": act[0],
                        "price": round(close, 2), "reason": act[1]})
        prev = {"short": short, "b_status": bottom["status"], "pa9": pa9}
    return {
        "ops": ops, "sys_pct": round(eq - 1, 4),
        "bh_pct": round(float(df_full["close"].iloc[end]) / c0 - 1, 4),
        "bars": end - cutoff_pos, "holding": pos > 0, "pos": round(pos, 2), "start_holding": start_holding,
    }


def scan_universe(universe: pd.DataFrame, cfg: dict, cache_dir: Path,
                  progress_cb=None, asof: str | None = None, fwd_days: int = 0,
                  simulate: bool = False) -> list[dict]:
    """对候选池批量分析，返回 analyze 结果列表（含 code/name/mktcap）。

    asof: 回测截止日（YYYY-MM-DD）——K线截断到该日后再分析。
    fwd_days: >0 时额外计算"截止日后 N 个交易日"的表现（收益/区间/之后的结构状态/是否触发纠错）。
    simulate: True 时按规则链逐日模拟（起始满仓；结构买卖 → 纠错 → 趋势离场）。
    """
    data_cfg = cfg["data"]
    count = data_cfg.get("kline_count", 320)
    hours = data_cfg.get("kline_cache_hours", 6)
    workers = data_cfg.get("fetch_workers", 10)
    min_bars = cfg["scan"].get("min_kline_bars", 120)

    count = estimate_kline_count(asof, count, warmup=max(220, min_bars))
    symbols = [to_tencent_symbol(c) for c in universe["code"]]
    klines = batch_klines(symbols, cache_dir / "kline", "day", count, hours, workers, progress_cb,
                          min_rows=count if asof else None)

    results = []
    for _, row in universe.iterrows():
        sym = to_tencent_symbol(row["code"])
        df_full = klines.get(sym)
        df = cut_asof(df_full, asof)
        if df is None or len(df) < min_bars:
            continue
        try:
            res = analyze(df, row["name"], row["code"])
            if fwd_days and df_full is not None and len(df) < len(df_full):
                res["fwd"] = forward_test(df, df_full, res, fwd_days)
            if simulate and df_full is not None and len(df) < len(df_full):
                res["sim"] = simulate_rules(df_full, len(df) - 1)
            res["mktcap"] = row["mktcap"]
            res["industry"] = row.get("industry")
            results.append(res)
        except Exception:  # noqa: BLE001
            continue
    return results


_FWD_STATUS = {"100": "100%", "70": "70%", "dunhua": "钝化", "invalid": "失效", "idle": "未触发", "none": "—"}


def fwd_display(fwd: dict | None) -> tuple[str, str]:
    """回测列文案 + 悬停详情。"""
    if not fwd or not fwd.get("bars"):
        return "—", "无后续K线（未设截止日或已到最新）"
    pct = fwd["pct"] * 100
    status = _FWD_STATUS.get(fwd.get("status"), "—")
    incomplete = fwd["bars"] < fwd["days"]
    cell = f"{pct:+.1f}%｜{status}" + ("*" if incomplete else "")
    title = (f"{fwd['days']}日后（截至 {fwd['asof_end']}，{fwd['bars']}/{fwd['days']} 根）："
             f"收益 {pct:+.1f}%；期间最高收盘 {fwd['max']*100:+.1f}% / 最低收盘 {fwd['min']*100:+.1f}%；"
             f"结构：{status}")
    if fwd.get("corrected") is True:
        title += f"；⚠ 触发纠错（{fwd['correction_date']} 收盘破纠错线）"
    elif fwd.get("corrected") is False:
        title += "；未触发纠错"
    if incomplete:
        title += f"（* 表示仅 {fwd['bars']}/{fwd['days']} 根K线）"
    return cell, title


def sim_display(sim: dict | None) -> tuple[str, str]:
    """规则模拟列文案 + 悬停详情（系统盈亏 vs 机械持有 + 操作时间线）。"""
    if not sim or not sim.get("bars"):
        return "—", "无后续K线（未设截止日或已到最新）"
    sys_pct, bh_pct = sim["sys_pct"] * 100, sim["bh_pct"] * 100
    ops = sim.get("ops") or []
    cell = f"{sys_pct:+.1f}%｜{len(ops)}笔"
    timeline = " → ".join(f"{o['date'][5:]} {o['action']} {o['price']}（{o['reason']}）" for o in ops) or "无操作"
    start = "满仓" if sim.get("start_holding") else "空仓"
    end_pos = round(float(sim.get("pos", 1.0 if sim.get("holding") else 0.0)) * 100)
    title = (f"规则模拟（{sim['bars']}根K线，起始{start}·按截止日仓位标准）：系统 {sys_pct:+.1f}% vs 机械持有 {bh_pct:+.1f}%；"
             f"期末仓位 {end_pos}%；操作：{timeline}")
    return cell, title


def results_to_df(results: list[dict]) -> pd.DataFrame:
    rows = []
    for r in results:
        row = summarize_row(r)
        row["市值(亿)"] = round(r.get("mktcap", 0) / 1e8, 0)
        row["板块"] = r.get("industry", "")
        if "fwd" in r:
            row["回测"], row["回测详情"] = fwd_display(r.get("fwd"))
        if "sim" in r:
            row["规则模拟"], row["规则模拟详情"] = sim_display(r.get("sim"))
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
        "status": r["bottom"]["status"],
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
    top_n = top_n or cfg["scan"].get("quick_top_n", 40)
    all_results: list[dict] = []
    for ind in industries:
        uni = build_universe(cfg, cache_dir, industry=ind, top_n=top_n)
        if uni.empty:
            continue
        res = scan_universe(uni, cfg, cache_dir, progress_cb)
        all_results.extend(res)
    return sector_summary(all_results), all_results
