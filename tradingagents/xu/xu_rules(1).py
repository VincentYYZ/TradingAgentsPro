# -*- coding: utf-8 -*-
"""徐老师结构引擎：钝化 → DIF 转折(70%) → 金叉/死叉(100%) → 纠错。

课程口径（8.6 结构量化标准 / 8.1 趋势为王结构修边 / 8.3 定量结构）：
- 钝化：价格创新低/新高 + DIF 不创新低/新高（两位有效数字比较）；角线 ≥2 根；两段之间有反向角线
- 参照段选择：从最近同色角线段向前搜索（钝化可间隔峰值）——
    · 找到「价格已破 + DIF 未新低」的段 → 钝化成立（可多个参照，级别不同）
    · 遇到「价格未破」的段 → 它就是当前下跌正在测试的"地板"，停止搜索（未触发状态）
    · 只差 DIF 条件的段 → 跳过继续向前（该峰值的钝化不成立）
- 结构 70%：钝化状态下 DIF 转折；结构 100%：金叉/死叉（角线翻色）
- 纠错：70% 阶段 DIF 反向 -> 纠错；100% 阶段收盘价创新低/新高 -> 纠错
- 失效线：参照段极值处的 DIF（跌破则该参照的钝化消失）
- 级别：时间跨度（两低点间交易日数）+ 下跌速度（速度越缓级别越大）
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .indicators import (bar_runs, channel_trend_text, dif_ge, duokong_channel, ma_series, macd, sig2,
                         swing_points, td_count, td_display)

MAX_REFS = 4   # 最多展示的参照段数量（由近到远）
SCAN_BARS = 200  # 向前搜索参照段的窗口（约 9 个月，避免引用过老的峰值）
MAX_SKIP = 3     # 连续 N 个「价格新高/低但 DIF 不配合」的峰值后停止回看（对应"钝化可间隔峰值"的合理上限）


def _extreme_in_seg(seg: dict, values, closes, dif, mode: str) -> dict:
    """段内极值（低/高）及其收盘口径极值、对应 DIF。"""
    s, e = seg["start"], seg["end"]
    if mode == "low":
        i = s + int(np.argmin(values[s : e + 1]))
        ci = s + int(np.argmin(closes[s : e + 1]))
        ext, ext_close = float(values[i]), float(closes[ci])
        ext_dif, close_dif = float(dif[i]), float(dif[ci])
        seg_dif_min = float(np.min(dif[s : e + 1]))
    else:
        i = s + int(np.argmax(values[s : e + 1]))
        ci = s + int(np.argmax(closes[s : e + 1]))
        ext, ext_close = float(values[i]), float(closes[ci])
        ext_dif, close_dif = float(dif[i]), float(dif[ci])
        seg_dif_min = float(np.max(dif[s : e + 1]))
    return {
        "idx": i, "ci": ci, "ext": ext, "ext_close": ext_close,
        "ext_dif": ext_dif, "close_dif": close_dif, "seg_dif_ext": seg_dif_min,
    }


def _level_label(span_days: int, slow: bool) -> str:
    if span_days >= 60:
        lv = "大级别"
    elif span_days >= 15:
        lv = "中等级别"
    else:
        lv = "小级别"
    return f"{lv}（跨度 {span_days} 个交易日，当前下跌{'较缓' if slow else '较急'}）"


def _scan_side(df: pd.DataFrame, dif, bar, runs: list[dict], side: str) -> dict:
    """side='bottom'（底结构，绿段）或 'top'（顶结构，红段）。"""
    closes = df["close"].to_numpy(float)
    highs = df["high"].to_numpy(float)
    lows = df["low"].to_numpy(float)
    dates = df["date"].to_numpy()
    values = lows if side == "bottom" else highs
    mode = "low" if side == "bottom" else "high"
    seg_color = "绿" if side == "bottom" else "红"
    segs = [r for r in runs if r["color"] == seg_color]

    out = {
        "status": "none", "label": "无结构", "ref": None, "refs": [],
        "floor": None, "cur_ext": None,
    }
    if len(segs) < 2:
        out["label"] = "无结构（角线段不足）"
        return out

    cur = segs[-1]
    cur_ext = _extreme_in_seg(cur, values, closes, dif, mode)
    out["cur_ext"] = {**cur_ext, "date": str(dates[cur_ext["idx"]])[:10]}
    if cur["end"] - cur["start"] + 1 < 2:  # 最新同色角线需 ≥2 根
        out["label"] = "无结构（最新角线不足 2 根）"
        return out

    # ---------- 向前搜索参照段 ----------
    refs: list[dict] = []
    floor: dict | None = None
    n_total = len(df)
    skipped = 0
    for seg in reversed(segs[:-1]):
        if seg["end"] < n_total - SCAN_BARS:
            break
        r = _extreme_in_seg(seg, values, closes, dif, mode)
        if side == "bottom":
            price_new = (cur_ext["ext"] < r["ext"]) or (cur_ext["ext_close"] < r["ext_close"])
            dif_ok = dif_ge(cur_ext["ext_dif"], r["ext_dif"]) or dif_ge(
                cur_ext["close_dif"], r["close_dif"]
            )
        else:
            price_new = (cur_ext["ext"] > r["ext"]) or (cur_ext["ext_close"] > r["ext_close"])
            dif_ok = dif_ge(r["ext_dif"], cur_ext["ext_dif"]) or dif_ge(
                r["close_dif"], cur_ext["close_dif"]
            )
        item = {
            "idx": r["idx"], "seg_start_idx": seg["start"], "seg_end_idx": seg["end"],
            "seg_start": str(dates[seg["start"]])[:10],
            "seg_end": str(dates[seg["end"]])[:10],
            "ext": r["ext"], "ext_close": r["ext_close"],
            "ext_dif": r["ext_dif"], "ext_dif_ext": r["seg_dif_ext"],
            "ext_date": str(dates[r["idx"]])[:10],
            "price_new": bool(price_new), "dif_ok": bool(dif_ok),
        }
        if price_new and dif_ok:
            refs.append(item)
            if len(refs) >= MAX_REFS:
                break
        elif not price_new:
            # 价格还没跌破/涨破 -> 这是"地板"，停止搜索
            floor = item
            break
        else:
            # price_new 成立但 DIF 条件不满足 -> 跳过该峰值继续向前（有上限）
            skipped += 1
            if skipped > MAX_SKIP:
                break

    # ---------- 未触发（地板）状态 ----------
    if not refs:
        if floor is not None:
            out.update({
                "status": "idle",
                "label": (
                    f"未触发：等待{'跌破' if side == 'bottom' else '突破'}参照位 "
                    f"{floor['ext_close']:.2f}（收盘）/ {floor['ext']:.2f}（{'低' if side == 'bottom' else '高'}点）"
                ),
                "floor": floor,
                "floor_dif_ok": floor["dif_ok"],
            })
        else:
            out["label"] = "无钝化（未找到满足条件的参照段）"
        return out

    # ---------- 钝化成立 ----------
    primary = refs[0]  # 最近的参照
    if side == "bottom":
        fail_line = primary["ext_dif"]
        fail_line2 = min(r["ext_dif"] for r in refs)  # 最深参照（失效的最后防线）
        cur_latest_dif = float(dif[-1])
        alive = dif_ge(cur_latest_dif, fail_line)
        buffer = cur_latest_dif - fail_line
    else:
        fail_line = primary["ext_dif"]
        fail_line2 = max(r["ext_dif"] for r in refs)
        cur_latest_dif = float(dif[-1])
        alive = dif_ge(fail_line, cur_latest_dif)
        buffer = fail_line - cur_latest_dif

    # DIF 极值（自当前段起点起）：转折判定
    s = cur["start"]
    seg_dif = dif[s:]
    k = int(np.argmin(seg_dif)) if side == "bottom" else int(np.argmax(seg_dif))
    dif_ext_idx = s + k
    turned, turn_idx = False, None
    for j in range(dif_ext_idx + 1, len(dif)):
        if (side == "bottom" and dif[j] > dif[dif_ext_idx]) or (
            side == "top" and dif[j] < dif[dif_ext_idx]
        ):
            turned, turn_idx = True, j
            break

    golden, golden_idx = False, None
    if turned:
        for j in range(turn_idx, len(bar)):
            if (side == "bottom" and bar[j] > 0) or (side == "top" and bar[j] < 0):
                golden, golden_idx = True, j
                break

    # 纠错基准（100% 后按收盘价创新低/新高纠错）
    end_idx = golden_idx or turn_idx or cur["end"]
    if side == "bottom":
        correction_line = float(np.min(closes[cur["start"] : end_idx + 1]))
    else:
        correction_line = float(np.max(closes[cur["start"] : end_idx + 1]))

    if not alive:
        status, label = "invalid", "钝化消失（DIF 跌破失效线）"
    elif golden:
        status, label = "100", "★结构 100%（金叉/死叉完成）"
    elif turned:
        status, label = "70", "结构 70%（DIF 已转折，等金叉/死叉补足）"
    else:
        status, label = "dunhua", "钝化成立·等 DIF 转折"

    # ---------- 级别 ----------
    span_days = int(cur_ext["idx"] - primary["idx"])
    ref_seg_start = primary["seg_start_idx"]
    ref_leg_days = max(1, primary["idx"] - ref_seg_start)
    cur_leg_days = max(1, cur_ext["idx"] - cur["start"])
    if side == "bottom":
        ref_speed = (float(closes[ref_seg_start]) - primary["ext_close"]) / primary["ext_close"] / ref_leg_days
        cur_speed = (float(closes[cur["start"]]) - cur_ext["ext_close"]) / cur_ext["ext_close"] / cur_leg_days
    else:
        ref_speed = (primary["ext_close"] - float(closes[ref_seg_start])) / primary["ext_close"] / ref_leg_days
        cur_speed = (cur_ext["ext_close"] - float(closes[cur["start"]])) / cur_ext["ext_close"] / cur_leg_days
    slow = cur_speed <= ref_speed

    out.update({
        "status": status, "label": label,
        "ref": primary, "refs": refs, "end_idx": end_idx,
        "fail_line": fail_line, "fail_line2": fail_line2, "buffer": buffer,
        "turned": turned, "turn_date": str(dates[turn_idx])[:10] if turn_idx else None,
        "golden": golden, "golden_date": str(dates[golden_idx])[:10] if golden_idx else None,
        "correction_line": correction_line,
        "level": _level_label(span_days, slow), "span_days": span_days,
        "deeper_refs": [
            {"date": r["ext_date"], "ext": r["ext"], "ext_close": r["ext_close"], "dif": r["ext_dif"]}
            for r in refs[1:]
        ],
    })
    return out


def _is_corrected(side: str, res: dict, closes) -> bool | None:
    """结构形成后是否已触发纠错：底部=收盘创新低、顶部=收盘创新高（信号失效）。"""
    if res.get("status") not in ("70", "100"):
        return None
    corr = res.get("correction_line")
    idx = res.get("end_idx")
    if corr is None or idx is None:
        return None
    tail = np.asarray(closes, dtype="float64")[idx + 1:]
    if not len(tail):
        return False
    return bool((tail < corr).any() if side == "bottom" else (tail > corr).any())


def _advice(bottom: dict, top: dict, channel: dict) -> str:
    """决策树建议（结构 × 趋势 → 动作）：顶部信号 → 底部信号 → 无结构时看趋势。"""
    short = (channel.get("short") or {}).get("state")
    trend_ok = short == "红"
    b_corr = bottom.get("correction_line")
    b_corr_txt = f"（纠错线 {b_corr:.2f}）" if isinstance(b_corr, (int, float)) else ""
    t_corr = top.get("correction_line")
    t_corr_txt = f"；收盘创新高 {t_corr:.2f} 即纠错" if isinstance(t_corr, (int, float)) else ""

    if top.get("status") in ("70", "100") and top.get("corrected"):
        return "⚠ 纠错买回：顶部信号已失效（不卖/买回）"
    if top.get("status") == "100":
        return ("结构卖点：持有者先减/卖出（修边）" + t_corr_txt) if trend_ok \
            else "卖出/离场：顶部结构100% + 趋势走弱"
    if top.get("status") == "70":
        return ("减仓观察：顶部70%，等死叉" + t_corr_txt) if trend_ok \
            else "减仓/离场：顶部70% + 趋势走弱"
    if bottom.get("status") in ("70", "100") and bottom.get("corrected"):
        return "⚠ 信号失效：底部结构已纠错（收盘创新低），离场/等新结构"
    if bottom.get("status") == "100":
        return "★共振买点：结构100% + 已过短期趋势（正常执行）" if trend_ok \
            else f"⚠ 逆势试错：小仓 + 严格纠错{b_corr_txt}（过短期趋势再加）"
    if bottom.get("status") == "70":
        return "买点观察：先买一半，等金叉补足（已过短期趋势）" if trend_ok \
            else f"⚠ 逆势试错：先买一半，等金叉{b_corr_txt}"
    if bottom.get("status") == "dunhua":
        return "等待：底部钝化成立，等 DIF 转折"
    if bottom.get("status") == "idle":
        return "观察：未触发（等跌破参照位）"
    if bottom.get("status") == "invalid":
        return "失效：钝化消失，等新结构"
    return ("趋势买点/持有：已过短期趋势（追突破；破位即离场）" if trend_ok
            else "趋势离场/空仓：破短期趋势（趋势优先，等翻红再进）")


def analyze(df: pd.DataFrame, name: str = "", code: str = "") -> dict:
    """对单只股票/指数的日线做徐氏结构分析。df 需含 date/open/close/high/low/volume，升序。"""
    df = df.dropna(subset=["close"]).reset_index(drop=True)
    closes = df["close"].to_numpy(float)
    highs = df["high"].to_numpy(float)
    lows = df["low"].to_numpy(float)
    vols = df["volume"].to_numpy(float)
    dif, dea, bar = macd(closes)
    runs = bar_runs(bar)

    bottom = _scan_side(df, dif, bar, runs, "bottom")
    top = _scan_side(df, dif, bar, runs, "top")

    channel = duokong_channel(highs, lows, closes)
    for key in ("short", "long"):
        idx = channel[key].get("since")
        channel[key]["since_date"] = str(df["date"].iloc[idx])[:10] if idx is not None else None

    bottom["corrected"] = _is_corrected("bottom", bottom, closes)
    top["corrected"] = _is_corrected("top", top, closes)

    ma = {}
    for w in (5, 10, 20, 30, 60, 120, 250):
        s = ma_series(closes, w)
        ma[f"ma{w}"] = None if np.isnan(s[-1]) else round(float(s[-1]), 2)
    bull = all(ma[k] for k in ("ma5", "ma10", "ma20", "ma30")) and (
        ma["ma5"] > ma["ma10"] > ma["ma20"] > ma["ma30"]
    )
    above20 = ma["ma20"] is not None and closes[-1] > ma["ma20"]
    above60 = ma["ma60"] is not None and closes[-1] > ma["ma60"]

    v5 = float(vols[-5:].mean()) if len(vols) >= 5 else None
    v20 = float(vols[-20:].mean()) if len(vols) >= 20 else None

    td_bottom = td_count(closes, "bottom")
    td_top = td_count(closes, "top")

    sw_lows = swing_points(lows, mode="low")
    sw_highs = swing_points(highs, mode="high")
    last_low = None
    last_high = None
    if sw_lows:
        i = sw_lows[-1]
        last_low = {"date": str(df["date"].iloc[i])[:10], "low": round(float(lows[i]), 2)}
    if sw_highs:
        i = sw_highs[-1]
        last_high = {"date": str(df["date"].iloc[i])[:10], "high": round(float(highs[i]), 2)}

    rebound_box = None
    cur_low = bottom.get("cur_ext", {}).get("ext") if bottom.get("cur_ext") else None
    if last_high and cur_low:
        hi = last_high["high"]
        if hi > cur_low:
            rng = hi - cur_low
            rebound_box = {
                "high": hi, "low": round(float(cur_low), 2),
                "p25": round(cur_low + rng * 0.25, 2),
                "p50": round(cur_low + rng * 0.50, 2),
                "p75": round(cur_low + rng * 0.75, 2),
            }

    # 综合结论（UI 用；结构买点区分趋势是否支持——趋势未过 = 逆势试错）
    ch_short = (channel.get("short") or {}).get("state")
    ch_long = (channel.get("long") or {}).get("state")
    trend_tag = f"{ch_long}+{ch_short}→{channel.get('position')}" if ch_short else "趋势未知"
    trend_ok = ch_short == "红"
    corr = bottom.get("correction_line")
    corr_txt = f"；纠错线 {corr:.2f}" if isinstance(corr, (int, float)) else ""
    t_corr = top.get("correction_line")
    t_corr_txt = f"；收盘创新高 {t_corr:.2f} 即纠错" if isinstance(t_corr, (int, float)) else ""
    if top["status"] == "100":
        verdict = ("⚠ 顶部结构 100% 已纠错（收盘创新高，信号失效：不卖/买回）" if top.get("corrected")
                   else f"★卖出/减仓信号：顶部结构 100%{t_corr_txt}")
    elif top["status"] == "70":
        verdict = ("⚠ 顶部结构 70% 已纠错（收盘创新高）" if top.get("corrected")
                   else f"警惕：顶部结构 70%（等死叉{t_corr_txt}）")
    elif bottom["status"] == "100":
        if bottom.get("corrected"):
            verdict = "⚠ 底部结构 100% 已纠错（收盘创新低，信号失效：离场）"
        elif trend_ok:
            verdict = f"★买入信号：底部结构 100%（已过短期趋势：{trend_tag}{corr_txt}）"
        else:
            verdict = f"⚠ 结构买点·逆势试错：底部结构 100%（趋势未过：{trend_tag}{corr_txt}）"
    elif bottom["status"] == "70":
        if bottom.get("corrected"):
            verdict = "⚠ 底部结构 70% 已纠错（收盘创新低）"
        elif trend_ok:
            verdict = f"买入观察：底部结构 70%（先买一半，等金叉补足；已过短期趋势{corr_txt}）"
        else:
            verdict = f"⚠ 结构买点·逆势试错：底部结构 70%（先买一半等金叉；趋势未过：{trend_tag}{corr_txt}）"
    elif bottom["status"] == "dunhua":
        verdict = "等待：底部钝化成立，等 DIF 转折"
    elif bottom["status"] == "idle":
        verdict = "观察：" + bottom["label"]
    elif bottom["status"] == "invalid":
        verdict = "失效：底部钝化消失，重新等待"
    else:
        verdict = "无底部结构信号"

    pct = None
    if len(closes) >= 2:
        pct = round((closes[-1] / closes[-2] - 1) * 100, 2)

    return {
        "code": code, "name": name,
        "asof": str(df["date"].iloc[-1])[:10],
        "close": round(float(closes[-1]), 2),
        "pct": pct,
        "dif": round(float(dif[-1]), 3),
        "dea": round(float(dea[-1]), 3),
        "bar": round(float(bar[-1]), 3),
        "bar_color": "红" if bar[-1] > 0 else "绿",
        "dif_sig2": sig2(float(dif[-1])),
        "channel": channel,
        "bottom": bottom,
        "top": top,
        "ma": ma,
        "bull": bool(bull),
        "above20": bool(above20),
        "above60": bool(above60),
        "vol_ratio_5_20": round(v5 / v20, 2) if v5 and v20 else None,
        "td_bottom": td_bottom,
        "td_top": td_top,
        "td_text": td_display(td_bottom, td_top),
        "last_low": last_low,
        "last_high": last_high,
        "rebound_box": rebound_box,
        "verdict": verdict,
        "advice": _advice(bottom, top, channel),
    }


def summarize_row(res: dict) -> dict:
    """把 analyze 结果压成一行（扫描表格用）。"""
    b, t = res["bottom"], res["top"]
    ch = res.get("channel") or {}
    status_map = {"100": "100%", "70": "70%", "dunhua": "钝化", "invalid": "失效", "idle": "未触发", "none": "—"}
    return {
        "代码": res.get("code", ""),
        "名称": res["name"],
        "现价": res["close"],
        "涨跌%": res["pct"],
        "状态": res["verdict"],
        "建议": res.get("advice"),
        "底部结构": status_map[b["status"]],
        "顶部结构": status_map[t["status"]],
        "趋势": channel_trend_text(ch) if ch else None,
        "仓位": ch.get("position") if ch else None,
        "路径": ("结构" if b["status"] in ("70", "100")
                 else ("趋势" if (ch.get("short") or {}).get("state") == "红" else "等待")),
        "DIF": res["dif"],
        "失效线": b.get("fail_line"),
        "纠错线": b.get("correction_line"),
        "级别": b.get("level", ""),
        "九转": res.get("td_text") or f"底{res['td_bottom']}/顶{res['td_top']}",
        "量比": res["vol_ratio_5_20"],
        "量比(5/20)": res["vol_ratio_5_20"],
        "多头排列": "是" if res["bull"] else "否",
    }
