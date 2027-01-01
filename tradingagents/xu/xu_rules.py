# -*- coding: utf-8 -*-
"""徐老师结构引擎：钝化 → DIF 转折(70%) → 金叉/死叉(100%) → 纠错。

课程口径（8.6 结构量化标准 / 8.1 趋势为王结构修边 / 8.3 定量结构）：
- 钝化：收盘价创新低/新高 + DIF 不创新低/新高（两位有效数字比较）；角线 ≥2 根；两段之间有反向角线
- 参照段选择：从最近同色角线段向前搜索（钝化可间隔峰值）——
    · 找到「价格已破 + DIF 未新低」的段 → 钝化成立（可多个参照，级别不同）
    · 遇到「价格未破」的段 → 它就是当前下跌正在测试的"地板"，停止搜索（未触发状态）
    · 只差 DIF 条件的段 → 跳过继续向前（该峰值的钝化不成立）
- 结构 70%：钝化状态下 DIF 转折；结构 100%：金叉/死叉（角线翻色）
- 纠错：70% 阶段 DIF 反向 -> 纠错；100% 阶段收盘价创新低/新高 -> 纠错
- 失效线：邻峰或隔峰独立的 DIF 极值，不要求与收盘极值同日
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

MAX_REFS = 2  # 8.1：邻峰，或中间隔一个同色峰


def _stamp(date) -> str:
    stamp = pd.Timestamp(date)
    return stamp.isoformat(sep=" ", timespec="minutes") if stamp.hour or stamp.minute else stamp.date().isoformat()


def _extreme_in_seg(seg: dict, values, closes, dif, mode: str) -> dict:
    """以收盘极值定位参照日；盘中高低点只用于展示和反弹框。"""
    s, e = seg["start"], seg["end"]
    extreme = np.min if mode == "low" else np.max
    locate = np.argmin if mode == "low" else np.argmax
    ci = s + int(locate(closes[s : e + 1]))
    di = s + int(locate(dif[s : e + 1]))
    return {
        "idx": ci, "ci": ci, "ext": float(extreme(values[s : e + 1])), "ext_close": float(closes[ci]),
        "dif_idx": di, "ext_dif": float(dif[di]), "close_dif": float(dif[ci]),
        "seg_dif_ext": float(dif[di]),
    }


def _level_label(span_days: int, slow: bool, survive_bars: int | None = None) -> str:
    if span_days >= 60:
        lv = "大级别"
    elif span_days >= 15:
        lv = "中等级别"
    else:
        lv = "小级别"
    extra = f"，线性估计剩余 {survive_bars} 根" if survive_bars is not None else ""
    return f"模型估计{lv}（跨度 {span_days} 根，本段{'较缓' if slow else '较急'}{extra}）"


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
    out["cur_ext"] = {**cur_ext, "date": _stamp(dates[cur_ext["idx"]])}
    colored = np.flatnonzero(bar[cur["start"]:cur["end"] + 1]) + cur["start"]
    if len(colored) < 2:
        out["label"] = "无结构（最新角线不足 2 根）"
        return out

    # ---------- 向前搜索参照段 ----------
    refs: list[dict] = []
    floor: dict | None = None
    invalid_ref = None
    s = cur["start"]
    # 价格突破与 DIF 不破必须同时存在，不能用后来的新低倒填之前的转折日。
    for distance, seg in enumerate(reversed(segs[-MAX_REFS - 1:-1]), 1):
        r = _extreme_in_seg(seg, values, closes, dif, mode)
        if side == "bottom":
            price_new = cur_ext["ext_close"] < r["ext_close"]
            dif_ok = dif_ge(cur_ext["ext_dif"], r["ext_dif"])
        else:
            price_new = cur_ext["ext_close"] > r["ext_close"]
            dif_ok = dif_ge(r["ext_dif"], cur_ext["ext_dif"])
        item = {
            "idx": r["idx"], "seg_start_idx": seg["start"], "seg_end_idx": seg["end"],
            "seg_start": _stamp(dates[seg["start"]]),
            "seg_end": _stamp(dates[seg["end"]]),
            "ext": r["ext"], "ext_close": r["ext_close"],
            "ext_dif": r["ext_dif"], "ext_dif_ext": r["seg_dif_ext"],
            "ext_date": _stamp(dates[r["idx"]]), "dif_date": _stamp(dates[r["dif_idx"]]),
            "distance": distance, "close_dif": r["close_dif"],
            "price_new": bool(price_new), "dif_ok": bool(dif_ok),
        }
        if not price_new:
            # 价格还没跌破/涨破 -> 这是"地板"，停止搜索
            floor = item
            break
        prices = closes[s:cur["end"] + 1]
        crossed = prices < r["ext_close"] if side == "bottom" else prices > r["ext_close"]
        start = max(int(colored[1]), s + int(np.flatnonzero(crossed)[0]))
        item["start_idx"] = start
        if dif_ok:
            refs.append(item)
        else:
            extreme = np.min if side == "bottom" else np.max
            first = float(extreme(dif[s:start + 1]))
            was_valid = dif_ge(first, r["ext_dif"]) if side == "bottom" else dif_ge(r["ext_dif"], first)
            if was_valid:
                invalid_ref = invalid_ref or item

    # ---------- 未触发（地板）状态 ----------
    if not refs and invalid_ref:
        refs.append(invalid_ref)
    if not refs:
        if floor is not None:
            out.update({
                "status": "idle",
                "label": (
                    f"未触发：等待{'跌破' if side == 'bottom' else '突破'}参照位 "
                    f"{floor['ext_close']:.2f}（收盘）"
                ),
                "floor": floor,
                "floor_dif_ok": floor["dif_ok"],
            })
        else:
            out["label"] = "无钝化（未找到满足条件的参照段）"
        return out

    # ---------- 钝化成立 ----------
    primary = refs[0]  # 最近的参照
    start = primary["start_idx"]
    out["dunhua_date"] = _stamp(dates[start])

    # DIF 转折（按两位有效数字 trunc_sig2 判定 70%）+ 70% 阶段反向纠错 + 金叉/死叉（100%）
    turned, turn_idx = False, None
    golden, golden_idx = False, None
    rev_corrected = False
    previous = trunc_sig2(float(dif[start]))
    for j in range(start + 1, len(dif)):
        flipped = (side == "bottom" and bar[j] > 0) or (side == "top" and bar[j] < 0)
        sig_j = trunc_sig2(float(dif[j]))
        delta = (sig_j - previous) if side == "bottom" else (previous - sig_j)
        previous = sig_j
        if flipped:
            if not turned or rev_corrected:
                turn_idx = j
            turned, golden, golden_idx, rev_corrected = True, True, j, False
            break
        if delta > 0 and (not turned or rev_corrected):
            turned, turn_idx, rev_corrected = True, j, False
        elif delta < 0 and turned:
            rev_corrected = True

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
        status, label = "invalid", f"钝化消失（DIF {'跌破' if side == 'bottom' else '突破'}失效线）"
        rev_corrected = False
    elif golden:
        status, label = "100", "结构 100%（反向角线确认）"
    elif rev_corrected:
        status, label = "70", "原结构 70% 已纠错，回到钝化，等待再次转折"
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
        "turned": turned, "turn_date": _stamp(dates[turn_idx]) if turn_idx else None,
        "age_bars": len(dif) - turn_idx if turn_idx and alive and not rev_corrected else None,
        "rev_corrected": bool(rev_corrected),
        "golden": golden, "golden_date": _stamp(dates[golden_idx]) if golden_idx else None,
        "correction_line": correction_line if status == "100" else None, "end_idx": int(end_idx),
        "level": _level_label(span_days, slow, survive_bars), "span_days": span_days,
        "deeper_refs": [
            {"date": r["ext_date"], "ext": r["ext"], "ext_close": r["ext_close"], "dif": r["ext_dif"]}
            for r in refs[1:]
        ],
    })
    return out


# ---------------------------------------------------------------- 纠错 / 建议 / 结论
def active_structure(struct: dict) -> bool:
    return struct["status"] in ("70", "100") and not struct.get("corrected")


def display_status(struct: dict) -> str:
    if struct.get("corrected"):
        return "dunhua" if struct.get("rev_corrected") else "corrected"
    return struct.get("status", "none")


def dunhua_nine(struct: dict, count: int) -> bool:
    """同一根上的钝化和第 9 次计数，不含九转延续。"""
    return display_status(struct) == "dunhua" and count == 9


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
    """仅陈述当前周期内发生的事件；个股技术状态不推导组合操作。"""
    sides = (("顶部", top), ("底部", bottom))
    if active_structure(top) and active_structure(bottom):
        return "顶底结构并存，复核形成时间及纠错状态"
    for side, state in sides:
        if active_structure(state):
            title = f"{side}结构{state['status']}%"
            if not state.get("event"):
                return f"{title} 存续（{state.get('turn_date') or '历史'} 转折），非当日新结构"
            rule = ("DIF 反向转折即纠错" if state["status"] == "70" else
                    f"收盘{'突破' if side == '顶部' else '跌破'} {state['correction_line']:.2f} 即纠错")
            return f"{title} 本期{state['event']}；{rule}"
    notes = []
    for side, state in sides:
        if state.get("corrected"):
            notes.append(f"{side}结构{state['status']}%已纠错" + ("，仍处钝化" if state.get("rev_corrected") else ""))
        elif state["status"] == "dunhua":
            notes.append(side + "钝化，等待 DIF 转折")
        elif state["status"] == "invalid":
            notes.append(side + "钝化消失")
    return "；".join(notes) or f"无新结构，通道基准{channel.get('position') or '无法确认'}"


def _verdict(bottom: dict, top: dict, channel: dict) -> str:
    return _advice(bottom, top, channel).replace("%已纠错", "% 已纠错") + "；" + channel_trend_text(channel)


def analyze(df: pd.DataFrame, name: str = "", code: str = "") -> dict:
    """对单只股票/指数的日线做徐氏结构分析。df 需含 date/open/close/high/low/volume，升序。"""
    df = df.reset_index(drop=True)
    if df.empty or df.date.isna().any() or not df.date.is_monotonic_increasing or df.date.duplicated().any():
        raise ValueError("行情日期缺失、重复或未升序")
    prices = df[["close", "high", "low"]].to_numpy(float)
    if not np.isfinite(prices).all() or (prices <= 0).any():
        raise ValueError("价格数据无效")
    closes = df["close"].to_numpy(float)
    highs = df["high"].to_numpy(float)
    lows = df["low"].to_numpy(float)
    vols = df["volume"].to_numpy(float)
    dates = df["date"].to_numpy()
    asof = _stamp(dates[-1])
    dif, dea, bar = macd(closes)
    runs = bar_runs(bar)

    bottom = _scan_side(df, dif, bar, runs, "bottom")
    top = _scan_side(df, dif, bar, runs, "top")
    bottom["corrected"] = _is_corrected("bottom", bottom, closes)
    top["corrected"] = _is_corrected("top", top, closes)
    for struct in (bottom, top):
        struct["effective_status"] = display_status(struct)
        if display_status(struct) == "corrected":
            struct["label"] = "原结构已纠错，收盘越过原结构极值"
            struct["age_bars"] = None
        struct["event"] = None
        if active_structure(struct):
            if struct["turn_date"] == asof:
                struct["event"] = "形成"
            elif struct["golden_date"] == asof:
                struct["event"] = "确认"

    channel = duokong_channel(highs, lows, closes, dates=dates)
    trend_red = channel["short"]["state"] == "红"

    raw_ma = {}
    for w in (5, 10, 20, 30, 60, 120, 250):
        s = ma_series(closes, w)
        raw_ma[w] = float(s[-1])
    ma = {f"ma{w}": round(v, 2) if np.isfinite(v) else None for w, v in raw_ma.items()}
    bull = raw_ma[5] > raw_ma[10] > raw_ma[20] > raw_ma[30]
    above20 = closes[-1] > raw_ma[20]
    above60 = closes[-1] > raw_ma[60]

    v5 = float(vols[-5:].mean()) if len(vols) >= 5 and np.isfinite(vols[-5:]).all() else None
    v20 = float(vols[-20:].mean()) if len(vols) >= 20 and np.isfinite(vols[-20:]).all() else None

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
    high_idx = None
    if cur_low:
        leg = next(seg for seg in reversed(runs) if seg["color"] == "绿")
        low_idx = leg["start"] + int(np.argmin(lows[leg["start"]:leg["end"] + 1]))
        high_idx = next((i for i in reversed(sw_highs) if i < low_idx), None)
    if high_idx is not None:
        hi = float(highs[high_idx])
        if hi > cur_low:
            rng = hi - cur_low
            rebound_box = {
                "high": round(hi, 2), "low": round(float(cur_low), 2),
                "high_date": _stamp(dates[high_idx]), "low_date": _stamp(dates[low_idx]),
                "p25": round(cur_low + rng * 0.25, 2),
                "p50": round(cur_low + rng * 0.50, 2),
                "p75": round(cur_low + rng * 0.75, 2),
            }

    pct = None
    if len(closes) >= 2:
        pct = round((closes[-1] / closes[-2] - 1) * 100, 2)

    changes = [label + "翻" + channel[key]["state"] for key, label in (("short", "短线"), ("long", "长线"))
               if channel[key].get("changed")]
    trend_event = "、".join(changes)
    structure_active = active_structure(bottom)
    top_active = active_structure(top)
    advice = _advice(bottom, top, channel)
    verdict = _verdict(bottom, top, channel)
    if dunhua_nine(top, td_top) or dunhua_nine(bottom, td_bottom):
        side = "顶部" if td_top == 9 else "底部"
        advice += f"；{side}钝化加9，非结构确认"
        verdict += f"；{side}钝化与第9根同周期，需复核环境"
    if trend_event:
        advice = trend_event + "；" + advice
        verdict = trend_event + "；" + verdict

    # 双路径（趋势为王，结构修边）
    structure_path = ("结构✅" if structure_active
                      else ("结构⚠已纠错" if bottom["status"] in ("70", "100") else "结构—"))
    trend_path = "趋势✅" if trend_red else "趋势—"
    active_path = ("顶部风险" if top_active or dunhua_nine(top, td_top) else
                   "结构✅" if structure_active else ("趋势✅" if trend_red else "等待"))

    return {
        "code": code, "name": name,
        "asof": asof, "trend_event": trend_event, "bars": len(df),
        "close": round(float(closes[-1]), 2),
        "pct": pct,
        "dif": round(float(dif[-1]), 3),
        "dea": round(float(dea[-1]), 3),
        "bar": round(float(bar[-1]), 8),
        "bar_color": "红" if bar[-1] > 0 else "绿" if bar[-1] < 0 else "零",
        "dif_sig2": sig2(float(dif[-1])),
        "bottom": bottom,
        "top": top,
        "ma": ma,
        "bull": bool(bull),
        "above20": bool(above20),
        "above60": bool(above60),
        "vol_ratio_5_20": round(v5 / v20, 2) if v5 and v20 else None,
        "volume_ratio": (round(float(vols[-1] / vols[-6:-1].mean()), 2)
                         if len(vols) >= 6 and np.isfinite(vols[-6:]).all() and (vols[-6:] > 0).all() else None),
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
    status_map = {"100": "100%", "70": "70%", "dunhua": "钝化", "corrected": "已纠错",
                  "invalid": "失效", "idle": "未触发", "none": "—"}
    return {
        "代码": res.get("code", ""),
        "名称": res["name"],
        "现价": res["close"],
        "涨跌%": res["pct"],
        "状态": res["verdict"],
        "底部结构": status_map[display_status(b)],
        "顶部结构": status_map[display_status(t)],
        "DIF": res["dif"],
        "失效线": b.get("fail_line"),
        "级别": b.get("level", ""),
        "九转": res.get("td_text", f"底{res['td_bottom']}/顶{res['td_top']}"),
        "量比(5/20)": res["vol_ratio_5_20"],
        "多头排列": "是" if res["bull"] else "否",
    }
