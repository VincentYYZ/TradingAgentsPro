# -*- coding: utf-8 -*-
"""板块曲线：用申万行业成分股合成等权板块指数，并在其上运行徐氏结构引擎。

为什么不用官方申万指数：官网未提供公开行情接口（腾讯/新浪均无 801xxx 代码）。
合成口径：各成分股收盘归一化到 1000 后等权平均（OHLC 同样处理，成交量求和），
得到"板块等权指数"——正好对应徐老师"板块整体行为"的观察方式。
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pandas as pd

from .datasource import batch_klines, cut_asof, estimate_kline_count, to_tencent_symbol
from .indicators import channel_trend_text
from .scan import build_universe
from .xu_rules import analyze


def _fetch_members(universe: pd.DataFrame, cfg: dict, cache_dir: Path, bars: int,
                   progress_cb=None, asof: str | None = None) -> dict[str, pd.DataFrame]:
    symbols = [to_tencent_symbol(c) for c in universe["code"]]
    hours = cfg["data"].get("kline_cache_hours", 6)
    workers = cfg["data"].get("fetch_workers", 10)
    bars = estimate_kline_count(asof, bars, warmup=bars + 20)
    return batch_klines(symbols, cache_dir / "kline", "day", bars, hours, workers, progress_cb,
                        min_rows=bars if asof else None)


def _compose_index(frames: dict[str, pd.DataFrame], bars: int) -> pd.DataFrame:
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


def _normalize_frames(klines: dict, universe: pd.DataFrame, bars: int,
                      asof: str | None = None) -> dict[str, pd.DataFrame]:
    frames = {}
    for _, row in universe.iterrows():
        sym = to_tencent_symbol(row["code"])
        df = cut_asof(klines.get(sym), asof)
        if df is None or len(df) < 60:
            continue
        d = df.tail(bars).copy()
        base = float(d["close"].iloc[0])
        if base <= 0:
            continue
        for col in ("open", "high", "low", "close"):
            d[col] = d[col] / base * 1000.0
        frames[row["code"]] = d
    return frames


def sector_curve(cfg: dict, cache_dir: Path, industry: str, bars: int = 260,
                 top_n: int | None = None, progress_cb=None, asof: str | None = None) -> dict:
    """合成板块等权指数 + 板块结构状态。asof: 回测截止日（YYYY-MM-DD），截断到该日。

    返回 {industry, index(df: date/open/high/low/close/volume), members, breadth, analysis}
    """
    cache_dir = Path(cache_dir)
    universe = build_universe(cfg, cache_dir, industry=industry, top_n=top_n)
    if universe.empty:
        return {"industry": industry, "error": "该行业没有满足条件的成分股"}

    klines = _fetch_members(universe, cfg, cache_dir, bars, progress_cb, asof=asof)
    frames = _normalize_frames(klines, universe, bars, asof=asof)
    if len(frames) < 5:
        return {"industry": industry, "error": f"有效成分股不足（{len(frames)} 只）"}

    idx, close_df = _compose_index(frames, bars)

    # 板块广度（最新交易日）
    last = close_df.iloc[-1]
    prev = close_df.iloc[-2] if len(close_df) >= 2 else last
    valid = last.notna() & prev.notna()
    up_ratio = float((last[valid] > prev[valid]).mean()) if valid.any() else None

    res = analyze(idx, f"申万·{industry}")
    res["industry"] = industry
    res["members"] = len(frames)
    res["breadth"] = None if up_ratio is None else round(up_ratio * 100, 1)
    pct5 = pct20 = None
    if len(idx) >= 6:
        pct5 = round((idx["close"].iloc[-1] / idx["close"].iloc[-6] - 1) * 100, 2)
    if len(idx) >= 21:
        pct20 = round((idx["close"].iloc[-1] / idx["close"].iloc[-21] - 1) * 100, 2)
    res["pct5"], res["pct20"] = pct5, pct20

    # 附均线（画图用）
    idx["ma20"] = idx["close"].rolling(20).mean()
    idx["ma60"] = idx["close"].rolling(60).mean()
    res["index"] = idx
    return res


def quick_sector_curves(cfg: dict, cache_dir: Path, industries: list[str],
                        top_n: int = 40, bars: int = 260, progress_cb=None) -> dict:
    """快速批量：每个行业取市值前 N 合成曲线（K线通常已被扫描缓存，很快）。

    返回 {industry: {index, pct5, pct20, breadth, members, verdict, bottom_status}}
    """
    cache_dir = Path(cache_dir)
    out = {}
    for i, ind in enumerate(industries):
        if progress_cb:
            progress_cb(i, len(industries), ind)
        try:
            universe = build_universe(cfg, cache_dir, industry=ind, top_n=top_n)
            if universe.empty:
                continue
            klines = _fetch_members(universe, cfg, cache_dir, bars)
            frames = _normalize_frames(klines, universe, bars)
            if len(frames) < 5:
                continue
            idx, close_df = _compose_index(frames, bars)
            last, prev = close_df.iloc[-1], close_df.iloc[-2] if len(close_df) >= 2 else close_df.iloc[-1]
            valid = last.notna() & prev.notna()
            res = analyze(idx, ind)
            out[ind] = {
                "index": idx,
                "members": len(frames),
                "breadth": None if not valid.any() else round(float((last[valid] > prev[valid]).mean()) * 100, 1),
                "pct5": round((idx["close"].iloc[-1] / idx["close"].iloc[-6] - 1) * 100, 2) if len(idx) >= 6 else None,
                "pct20": round((idx["close"].iloc[-1] / idx["close"].iloc[-21] - 1) * 100, 2) if len(idx) >= 21 else None,
                "verdict": res["verdict"],
                "bottom_status": res["bottom"]["status"],
                "bottom_label": res["bottom"]["label"],
                "top_status": res["top"]["status"],
                "position": res["channel"]["position"],
                "trend_text": channel_trend_text(res["channel"]),
                "td_text": res["td_text"],
                "advice": res["advice"],
                "asof": res["asof"],
                "close": res["close"],
            }
        except Exception:  # noqa: BLE001
            continue
    if progress_cb:
        progress_cb(len(industries), len(industries), "完成")
    return out
