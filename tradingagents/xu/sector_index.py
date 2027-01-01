# -*- coding: utf-8 -*-
"""板块曲线：用申万行业成分股合成等权板块指数，并在其上运行徐氏结构引擎。

为什么不用官方申万指数：官网未提供公开行情接口（腾讯/新浪均无 801xxx 代码）。
合成口径：各成分股收盘归一化到 1000 后等权平均（OHLC 同样处理，成交量求和），
得到"板块等权指数"——正好对应徐老师"板块整体行为"的观察方式。

移植自 xu-agent（`xuagent/sector_index.py`），并补充 asof（回测截止日）与
板块自身的结构/趋势/仓位/九转/建议字段（供前端「板块概览/板块扫描」使用）。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .datasource import batch_klines, completed_days, cut_asof, estimate_kline_count, to_tencent_symbol
from .scan import build_universe
from .xu_rules import analyze, display_status


def _fetch_members(universe: pd.DataFrame, cfg: dict, cache_dir: Path, bars: int,
                   progress_cb=None, force: bool = False) -> dict[str, pd.DataFrame]:
    symbols = [to_tencent_symbol(c) for c in universe["code"]]
    hours = cfg.get("data", {}).get("kline_cache_hours", 6)
    workers = cfg.get("data", {}).get("fetch_workers", 10)
    return batch_klines(symbols, Path(cache_dir) / "kline", "day", bars, hours, workers,
                        progress_cb, force=force)


def _compose_index(frames: dict[str, pd.DataFrame], bars: int):
    """把 {code: 归一化df} 合成为等权板块指数（OHLC 平均、成交量求和）。"""
    all_dates = sorted(set().union(*[set(f["date"]) for f in frames.values()]))
    close_mat = {code: f.set_index("date")["close"].reindex(all_dates) for code, f in frames.items()}
    close_df = pd.DataFrame(close_mat, index=all_dates)
    ohlc = {}
    for col in ("open", "high", "low"):
        mat = pd.DataFrame({c: f.set_index("date")[col].reindex(all_dates) for c, f in frames.items()})
        ohlc[col] = mat.mean(axis=1)
    vol = pd.DataFrame({c: f.set_index("date")["volume"].reindex(all_dates) for c, f in frames.items()})
    idx = pd.DataFrame({
        "date": pd.to_datetime(all_dates),
        "open": ohlc["open"].values, "high": ohlc["high"].values,
        "low": ohlc["low"].values, "close": close_df.mean(axis=1).values,
        "volume": vol.sum(axis=1).values,
    }).dropna(subset=["close"]).reset_index(drop=True)
    return idx, close_df


def _normalize_frames(klines: dict, universe: pd.DataFrame, bars: int) -> dict[str, pd.DataFrame]:
    frames = {}
    for _, row in universe.iterrows():
        sym = to_tencent_symbol(row["code"])
        df = klines.get(sym)
        if df is None or len(df) < 60:
            continue
        d = completed_days(df).tail(bars).copy()
        if len(d) < 60:
            continue
        base = float(d["close"].iloc[0])
        if base <= 0:
            continue
        for col in ("open", "high", "low", "close"):
            d[col] = d[col] / base * 1000.0
        frames[row["code"]] = d
    return frames


OVERVIEW_RETURN_PERIODS = (30, 60, 90, 120)


def period_return(closes, days: int) -> float | None:
    """按交易日计算区间涨跌幅，历史不足时不推测结果。"""
    if len(closes) <= days:
        return None
    try:
        last, previous = float(closes[-1]), float(closes[-days - 1])
        if not np.isfinite(last) or not np.isfinite(previous) or previous <= 0:
            return None
        return round((last / previous - 1) * 100, 2)
    except (TypeError, ValueError, IndexError):
        return None


def _payload_from_analysis(res: dict, idx: pd.DataFrame, close_df: pd.DataFrame,
                           industry: str, bars: int) -> dict:
    """把板块指数分析结果整理成前端 payload（板块自身数据）。"""
    ch = res.get("channel", {})
    last = close_df.iloc[-1]
    prev = close_df.iloc[-2] if len(close_df) >= 2 else last
    valid = last.notna() & prev.notna()
    breadth = None if not valid.any() else round(float((last[valid] > prev[valid]).mean()) * 100, 1)
    return {
        "industry": industry,
        "members": res.get("members"),
        "breadth": breadth,
        "pct5": round((idx["close"].iloc[-1] / idx["close"].iloc[-6] - 1) * 100, 2) if len(idx) >= 6 else None,
        "pct20": round((idx["close"].iloc[-1] / idx["close"].iloc[-21] - 1) * 100, 2) if len(idx) >= 21 else None,
        **{f"pct{days}": period_return(idx["close"].to_numpy(), days) for days in OVERVIEW_RETURN_PERIODS},
        "verdict": res.get("verdict"),
        "bottom_status": display_status(res.get("bottom", {})),
        "bottom_label": res.get("bottom", {}).get("label"),
        "top_status": display_status(res.get("top", {})),
        "position": ch.get("position"),
        "trend_text": res.get("trend_short"),
        "td_text": res.get("td_text"),
        "advice": res.get("advice"),
        "asof": res.get("asof"),
        "close": res.get("close"),
    }


def sector_curve(cfg: dict, cache_dir: Path, industry: str, bars: int = 260,
                 top_n: int | None = None, asof: str | None = None,
                 progress_cb=None) -> dict:
    """合成板块等权指数 + 板块结构状态。

    返回 {industry, index(df: date/open/high/low/close/volume/ma20/ma60), members, breadth, analysis}
    """
    cache_dir = Path(cache_dir)
    fetch_bars = estimate_kline_count(asof, bars, cap=1000) if asof else bars
    universe = build_universe(cfg, cache_dir, industry=industry, top_n=top_n)
    if universe.empty:
        return {"industry": industry, "error": "该行业没有满足条件的成分股"}

    klines = _fetch_members(universe, cfg, cache_dir, fetch_bars, progress_cb)
    if asof:
        klines = {k: (cut_asof(v, asof) if v is not None else None) for k, v in klines.items()}
    frames = _normalize_frames(klines, universe, fetch_bars)
    if len(frames) < 5:
        return {"industry": industry, "error": f"有效成分股不足（{len(frames)} 只）"}

    idx, close_df = _compose_index(frames, fetch_bars)

    res = analyze(idx, f"申万·{industry}")
    res["industry"] = industry
    res["members"] = len(frames)
    payload = _payload_from_analysis(res, idx, close_df, industry, fetch_bars)
    res.update({k: payload[k] for k in ("members", "breadth", "pct5", "pct20")})

    # 附均线（画图用）
    idx["ma20"] = idx["close"].rolling(20).mean()
    idx["ma60"] = idx["close"].rolling(60).mean()
    res["index"] = idx
    return res


def quick_group_curves(cfg: dict, cache_dir: Path, groups: dict[str, pd.DataFrame],
                       bars: int = 260, asof: str | None = None,
                       progress_cb=None, force_klines: bool = False) -> dict:
    """按显式成分分组批量合成等权板块指数（供东财二级行业概览使用）。

    groups: {industry: DataFrame(code, name, mktcap)}
    """
    cache_dir = Path(cache_dir)
    fetch_bars = estimate_kline_count(asof, bars, cap=1000) if asof else bars
    out = {}
    for i, (ind, universe) in enumerate(groups.items()):
        if progress_cb:
            progress_cb(i, len(groups), ind)
        if universe is None or universe.empty:
            continue
        try:
            klines = _fetch_members(universe, cfg, cache_dir, fetch_bars, force=force_klines)
            if asof:
                klines = {k: (cut_asof(v, asof) if v is not None else None) for k, v in klines.items()}
            frames = _normalize_frames(klines, universe, fetch_bars)
            if len(frames) < 5:
                continue
            idx, close_df = _compose_index(frames, fetch_bars)
            res = analyze(idx, ind)
            res["members"] = len(frames)
            item = _payload_from_analysis(res, idx, close_df, ind, fetch_bars)
            item["index"] = idx
            out[ind] = item
        except Exception:  # noqa: BLE001
            continue
    if progress_cb:
        progress_cb(len(groups), len(groups), "完成")
    return out


def quick_sector_curves(cfg: dict, cache_dir: Path, industries: list[str],
                        top_n: int = 40, bars: int = 260, asof: str | None = None,
                        force: bool = False, progress_cb=None) -> dict:
    """快速批量：每个行业取市值前 N 合成曲线（K线通常已被扫描缓存，很快）。

    返回 {industry: {index, members, breadth, pct5, pct20, verdict, bottom_status,
                     bottom_label, top_status, position, trend_text, td_text, advice, asof, close}}
    """
    cache_dir = Path(cache_dir)
    fetch_bars = estimate_kline_count(asof, bars, cap=1000) if asof else bars
    out = {}
    for i, ind in enumerate(industries):
        if progress_cb:
            progress_cb(i, len(industries), ind)
        try:
            universe = build_universe(cfg, cache_dir, industry=ind, top_n=top_n)
            if universe.empty:
                continue
            klines = _fetch_members(universe, cfg, cache_dir, fetch_bars)
            if asof:
                klines = {k: (cut_asof(v, asof) if v is not None else None) for k, v in klines.items()}
            frames = _normalize_frames(klines, universe, fetch_bars)
            if len(frames) < 5:
                continue
            idx, close_df = _compose_index(frames, fetch_bars)
            res = analyze(idx, ind)
            res["members"] = len(frames)
            item = _payload_from_analysis(res, idx, close_df, ind, fetch_bars)
            item["index"] = idx
            out[ind] = item
        except Exception:  # noqa: BLE001
            continue
    if progress_cb:
        progress_cb(len(industries), len(industries), "完成")
    return out
