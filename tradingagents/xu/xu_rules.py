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

移植自 xu-agent（`xuagent/xu_rules.py`），并补充：
- `channel`（多空通道四象限）+ `advice`（决策树：顶部 → 底部 → 趋势）+ `verdict`（含趋势语境）
- 双路径（结构路径 / 趋势路径 / 当前路径）+ `td_text`（九转列文案）+ `corrected`（纠错标记）
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .indicators import (
    bar_runs,
    channel_trend_text,
    dif_ge,
    duokong_channel,
    ma_series,
    macd,
    sig2,
    swing_points,
    td_count,
    td_display,
    trunc_sig2,
)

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


def _level_label(span_days: int, slow: bool, survive_bars: int | None = None) -> str:
    if span_days >= 60:
        lv = "大级别"
    elif span_days >= 15:
        lv = "中等级别"
    else:
        lv = "小级别"
    extra = f"，约可维持 {survive_bars} 个交易日" if survive_bars is not None else ""
    return f"{lv}（跨度 {span_days} 个交易日，当前下跌{'较缓' if slow else '较急'}{extra}）"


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
    s = cur["start"]
    seg_dif = dif[s : cur["end"] + 1]
    k = int(np.argmin(seg_dif)) if side == "bottom" else int(np.argmax(seg_dif))
    dif_ext_idx = s + k

    # DIF 转折（按两位有效数字 trunc_sig2 判定 70%）+ 70% 阶段反向纠错 + 金叉/死叉（100%）
    ext_sig = trunc_sig2(float(dif[dif_ext_idx]))
    turned, turn_idx = False, None
    golden, golden_idx = False, None
    rev_corrected = False
    peak_sig = trough_sig = None

    for j in range(dif_ext_idx + 1, len(dif)):
        flipped = (side == "bottom" and bar[j] > 0) or (side == "top" and bar[j] < 0)
        sig_j = trunc_sig2(float(dif[j]))
        if not turned:
            if (side == "bottom" and sig_j > ext_sig) or (side == "top" and sig_j < ext_sig):
                turned, turn_idx = True, j
                peak_sig = sig_j
            elif flipped:
                turned, turn_idx = True, j
                golden, golden_idx = True, j
                break
        else:
            if flipped:
                golden, golden_idx = True, j
                rev_corrected = False
                break
            if not rev_corrected:
                if (side == "bottom" and sig_j > peak_sig) or (side == "top" and sig_j < peak_sig):
                    peak_sig = sig_j
                elif (side == "bottom" and sig_j < peak_sig) or (side == "top" and sig_j > peak_sig):
                    rev_corrected = True
                    trough_sig = sig_j
            else:
                if (side == "bottom" and sig_j < trough_sig) or (side == "top" and sig_j > trough_sig):
                    trough_sig = sig_j
                elif (side == "bottom" and sig_j > trough_sig) or (side == "top" and sig_j < trough_sig):
                    rev_corrected = False
                    turn_idx = j
                    peak_sig = sig_j

    # 失效线校验：在当前角线段内（至金叉/死叉完成前，若未完成则至最新一根）是否曾经跌破/突破失效线
    end_limit = golden_idx if golden else len(dif) - 1
    if side == "bottom":
        fail_line = primary["ext_dif"]
        fail_line2 = min(r["ext_dif"] for r in refs)  # 最深参照（失效的最后防线）
        cur_latest_dif = float(dif[-1])
        worst_dif = float(np.min(dif[s : end_limit + 1]))
        alive = dif_ge(worst_dif, fail_line) and (golden or dif_ge(cur_latest_dif, fail_line))
        buffer = cur_latest_dif - fail_line
    else:
        fail_line = primary["ext_dif"]
        fail_line2 = max(r["ext_dif"] for r in refs)
        cur_latest_dif = float(dif[-1])
        worst_dif = float(np.max(dif[s : end_limit + 1]))
        alive = dif_ge(fail_line, worst_dif) and (golden or dif_ge(fail_line, cur_latest_dif))
        buffer = fail_line - cur_latest_dif

    # 纠错基准（100% 后按收盘价创新低/新高纠错）
    end_idx = golden_idx or turn_idx or cur["end"]
    if side == "bottom":
        correction_line = float(np.min(closes[cur["start"] : end_idx + 1]))
    else:
        correction_line = float(np.max(closes[cur["start"] : end_idx + 1]))

    if not alive:
        status, label = "invalid", "钝化消失（DIF 跌破失效线）"
        rev_corrected = False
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

    survive_bars = None
    if alive and status in ("dunhua", "70") and buffer > 0:
        prev_idx = max(0, s - 1)
        elapsed = len(dif) - 1 - prev_idx
        if elapsed > 0:
            slope = ((dif[prev_idx] - dif[-1]) if side == "bottom" else (dif[-1] - dif[prev_idx])) / elapsed
            if slope > 1e-6:
                survive_bars = max(1, min(99, int(round(buffer / slope))))

    out.update({
        "status": status, "label": label,
        "ref": primary, "refs": refs,
        "fail_line": fail_line, "fail_line2": fail_line2, "buffer": buffer,
        "survive_bars": survive_bars,
        "turned": turned, "turn_date": str(dates[turn_idx])[:10] if turn_idx else None,
        "rev_corrected": bool(rev_corrected),
        "golden": golden, "golden_date": str(dates[golden_idx])[:10] if golden_idx else None,
        "correction_line": correction_line, "end_idx": int(end_idx),
        "level": _level_label(span_days, slow, survive_bars), "span_days": span_days,
        "deeper_refs": [
            {"date": r["ext_date"], "ext": r["ext"], "ext_close": r["ext_close"], "dif": r["ext_dif"]}
            for r in refs[1:]
        ],
    })
    return out


# ---------------------------------------------------------------- 纠错 / 建议 / 结论
def _is_corrected(side: str, struct: dict, closes) -> bool | None:
    """结构形成后：70% 由 DIF 反向转折纠错；100% 由收盘价创新低/新高纠错。

    仅对已形成的结构（70%/100%）判定；钝化/未触发等阶段不适用，返回 None。
    """
    if not struct or struct.get("status") not in ("70", "100"):
        return None
    if struct.get("status") == "70":
        return bool(struct.get("rev_corrected", False))
    line = struct.get("correction_line")
    idx = struct.get("end_idx")
    if line is None or idx is None:
        return None
    closes = np.asarray(closes, dtype="float64")
    after = closes[int(idx) + 1 :]
    if len(after) == 0:
        return False
    return bool(np.any(after < line)) if side == "bottom" else bool(np.any(after > line))


def _advice(bottom: dict, top: dict, channel: dict) -> str:
    """建议（决策树）：顶部信号 → 底部信号 → 无结构时看趋势。"""
    trend_red = (channel.get("short") or {}).get("state") == "红"
    b_status, t_status = bottom.get("status"), top.get("status")
    b_corr, t_corr = bottom.get("corrected"), top.get("corrected")
    b_line, t_line = bottom.get("correction_line"), top.get("correction_line")

    def _line(v) -> str:
        return f"{float(v):.2f}" if v is not None else "—"

    # ① 顶部信号优先
    if t_status == "100":
        if t_corr:
            if trend_red:
                return "⚠ 纠错买回：顶部信号已失效（不卖/买回）"
            return "趋势离场/空仓：破短期趋势（趋势优先，等翻红再进）"
        if trend_red:
            return f"结构卖点：持有者先减/卖出（修边）；收盘创新高 {_line(t_line)} 即纠错"
        return "卖出/离场：顶部结构100% + 趋势走弱"
    if t_status == "70":
        if t_corr:
            if trend_red:
                return "⚠ 70%已纠错：DIF 再次向上转折（仍处钝化，先买回/防双重顶）"
            return "趋势离场/空仓：顶部70%已纠错但破短期趋势（等翻红再进）"
        if trend_red:
            return f"减仓观察：顶部70%，等死叉；收盘创新高 {_line(t_line)} 即纠错"
        return "减仓/离场：顶部70% + 趋势走弱"

    # ② 底部信号
    if b_status == "100":
        if b_corr:
            return "⚠ 信号失效：底部结构已纠错（收盘创新低），离场/等新结构"
        if trend_red:
            return "★共振买点：结构100% + 已过短期趋势（正常执行）"
        return f"⚠ 逆势试错：小仓 + 严格纠错（纠错线 {_line(b_line)}）（过短期趋势再加）"
    if b_status == "70":
        if b_corr:
            if trend_red:
                return "⚠ 70%已纠错：DIF 再次向下转折（仍处钝化，暂减/等二次转折）"
            return "⚠ 70%已纠错：DIF 再次向下转折（仍处钝化，离场/等二次转折）"
        if trend_red:
            return "买点观察：先买一半，等金叉补足（已过短期趋势）"
        return f"⚠ 逆势试错：先买一半，等金叉（纠错线 {_line(b_line)}）"
    if b_status == "dunhua":
        return "等待：底部钝化成立，等 DIF 转折"
    if b_status == "invalid":
        return "失效：钝化消失，等新结构"
    if b_status == "idle":
        return "观察：未触发（等跌破参照位）"

    # ③ 无结构：看趋势
    if trend_red:
        return "趋势买点/持有：已过短期趋势（追突破；破位即离场）"
    return "趋势离场/空仓：破短期趋势（趋势优先，等翻红再进）"


def _verdict(bottom: dict, top: dict, channel: dict) -> str:
    """综合结论（含趋势语境）：结构买点带趋势判定（★买入信号 / ⚠ 逆势试错）。"""
    trend_red = (channel.get("short") or {}).get("state") == "红"
    position = channel.get("position", "空仓")
    b, t = bottom.get("status"), top.get("status")

    def _line(v) -> str:
        return f"{float(v):.2f}" if v is not None else "—"

    if t == "100":
        return ("★卖出/减仓信号：顶部结构 100%" if not top.get("corrected")
                else "顶部结构 100% 已纠错（信号失效）")
    if t == "70":
        if top.get("corrected"):
            return "顶部结构 70% 已纠错（DIF 再次向上转折，仍处钝化）"
        return "警惕：顶部结构 70%（等死叉）"
    if b == "100":
        if bottom.get("corrected"):
            return "⚠ 信号失效：底部结构已纠错（收盘创新低）"
        if trend_red:
            return "★买入信号：底部结构 100%（钝化→转折→金叉全程走完）· 已过短期趋势"
        return (f"⚠ 逆势试错（仓位：{position}）：底部结构 100% 但趋势未过，"
                f"小仓 + 严格纠错（纠错线 {_line(bottom.get('correction_line'))}）")
    if b == "70":
        if bottom.get("corrected"):
            return "⚠ 信号失效：底部结构 70% 已纠错（DIF 再次向下转折，仍处钝化）"
        if trend_red:
            return "买入观察：底部结构 70%（先买一半，等金叉补足）· 已过短期趋势"
        return (f"⚠ 逆势试错（仓位：{position}）：底部结构 70%（先买一半，等金叉），"
                f"纠错线 {_line(bottom.get('correction_line'))}")
    if b == "dunhua":
        return "等待：底部钝化成立，等 DIF 转折"
    if b == "idle":
        return "观察：" + bottom.get("label", "")
    if b == "invalid":
        return "失效：底部钝化消失，重新等待"
    return "无底部结构信号"


def analyze(df: pd.DataFrame, name: str = "", code: str = "") -> dict:
    """对单只股票/指数的日线做徐氏结构分析。df 需含 date/open/close/high/low/volume，升序。"""
    df = df.dropna(subset=["close"]).reset_index(drop=True)
    closes = df["close"].to_numpy(float)
    highs = df["high"].to_numpy(float)
    lows = df["low"].to_numpy(float)
    vols = df["volume"].to_numpy(float)
    dates = df["date"].to_numpy()
    dif, dea, bar = macd(closes)
    runs = bar_runs(bar)

    bottom = _scan_side(df, dif, bar, runs, "bottom")
    top = _scan_side(df, dif, bar, runs, "top")
    bottom["corrected"] = _is_corrected("bottom", bottom, closes)
    top["corrected"] = _is_corrected("top", top, closes)

    channel = duokong_channel(highs, lows, closes, dates=dates)
    trend_red = channel["short"]["state"] == "红"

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

    pct = None
    if len(closes) >= 2:
        pct = round((closes[-1] / closes[-2] - 1) * 100, 2)

    advice = _advice(bottom, top, channel)
    verdict = _verdict(bottom, top, channel)

    # 双路径（趋势为王，结构修边）
    structure_active = bottom["status"] in ("70", "100") and not bottom.get("corrected")
    structure_path = ("结构✅" if structure_active
                      else ("结构⚠已纠错" if bottom["status"] in ("70", "100") else "结构—"))
    trend_path = "趋势✅" if trend_red else "趋势—"
    active_path = "结构✅" if structure_active else ("趋势✅" if trend_red else "等待")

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
        "channel": channel,
        "trend_state": f"{channel['long']['state']}+{channel['short']['state']}",
        "trend_short": channel_trend_text(channel),
        "structure_path": structure_path,
        "trend_path": trend_path,
        "active_path": active_path,
        "advice": advice,
        "verdict": verdict,
    }


def summarize_row(res: dict) -> dict:
    """把 analyze 结果压成一行（扫描表格用）。"""
    b, t = res["bottom"], res["top"]
    status_map = {"100": "100%", "70": "70%", "dunhua": "钝化", "invalid": "失效", "idle": "未触发", "none": "—"}
    return {
        "代码": res.get("code", ""),
        "名称": res["name"],
        "现价": res["close"],
        "涨跌%": res["pct"],
        "状态": res["verdict"],
        "底部结构": status_map[b["status"]],
        "顶部结构": status_map[t["status"]],
        "DIF": res["dif"],
        "失效线": b.get("fail_line"),
        "级别": b.get("level", ""),
        "九转": res.get("td_text", f"底{res['td_bottom']}/顶{res['td_top']}"),
        "量比(5/20)": res["vol_ratio_5_20"],
        "多头排列": "是" if res["bull"] else "否",
    }
