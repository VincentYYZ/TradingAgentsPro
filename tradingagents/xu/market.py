# -*- coding: utf-8 -*-
"""大盘模块：关键指数结构状态 + 徐老师日报解析（仓位/要点）。"""
from __future__ import annotations

import re
from pathlib import Path

from .datasource import cached_kline
from .indicators import channel_trend_text, duokong_channel
from .xu_rules import analyze


def market_overview(cfg: dict, cache_dir: Path, force: bool = False) -> list[dict]:
    """各关键指数的徐氏结构状态。"""
    out = []
    count = cfg["data"].get("kline_count", 320)
    hours = cfg["data"].get("kline_cache_hours", 6)
    for item in cfg["market"]["indices"]:
        sym, name = item["code"], item["name"]
        try:
            df = cached_kline(sym, "day", count, cache_dir, cache_hours=hours, force=force)
            res = analyze(df, name)
            res["code"] = sym
            out.append(res)
        except Exception as e:  # noqa: BLE001
            out.append({"name": name, "code": sym, "error": str(e)})
    return out


def trend_proxy(cfg: dict, cache_dir: Path) -> dict:
    """多空通道（仿交易师口径）：上证指数短线 EMA(H/L,25) + 长线 EMA(H/L,90) → 四象限仓位。"""
    sym = cfg["market"]["indices"][0]["code"]
    short_span = cfg["market"].get("channel_short", 25)
    long_span = cfg["market"].get("channel_long", 90)
    df = cached_kline(sym, "day", max(160, long_span + 60), cache_dir,
                      cache_hours=cfg["data"].get("kline_cache_hours", 6))
    ch = duokong_channel(df["high"], df["low"], df["close"], short_span, long_span)
    return {
        "close": ch["close"], "fast": ch["short"]["upper"], "slow": ch["long"]["upper"],
        "fast_n": short_span, "slow_n": long_span,
        "state": f"长线{ch['long']['state']} + 短线{ch['short']['state']}",
        "pos": ch["position"],
        "note": "仿交易师口径（短线 EMA(H/L,25)、长线 EMA(H/L,90)，滞回状态机）；实盘徐老师保留底仓、分笔加减",
        "gap_text": channel_trend_text(ch),
        "short_state": ch["short"]["state"], "long_state": ch["long"]["state"],
        "short_upper": ch["short"]["upper"], "short_lower": ch["short"]["lower"],
        "long_upper": ch["long"]["upper"], "long_lower": ch["long"]["lower"],
        "short_flip_gap": ch["short"]["flip_gap"], "short_flip_gap_pct": ch["short"].get("flip_gap_pct"),
        "short_flip_to": ch["short"]["flip_to"],
        "long_flip_gap": ch["long"]["flip_gap"], "long_flip_gap_pct": ch["long"].get("flip_gap_pct"),
        "long_flip_to": ch["long"]["flip_to"],
    }


_REPORT_DATE = re.compile(r"(20\d{2})[.\-年](\d{1,2})[.\-月](\d{1,2})")
_POS_PATTERNS = [
    (re.compile(r"([0-9一二三四五六七八九十])成仓"), lambda m: f"{m.group(1)}成仓"),
    (re.compile(r"满仓"), lambda m: "满仓"),
    (re.compile(r"空仓"), lambda m: "空仓"),
    (re.compile(r"半仓"), lambda m: "半仓"),
]


def latest_report(report_dir: Path) -> dict:
    """解析徐老师最新日报：日期 + 仓位 + 关键摘录。"""
    report_dir = Path(report_dir)
    if not report_dir.exists():
        return {"found": False, "error": f"日报目录不存在: {report_dir}"}
    files = sorted(
        [f for f in report_dir.glob("*.md") if f.is_file()],
        key=lambda f: (_REPORT_DATE.search(f.name).groups() if _REPORT_DATE.search(f.name) else ("0", "0", "0")),
        reverse=True,
    )
    if not files:
        return {"found": False, "error": "日报目录里没有 .md 文件"}
    latest = files[0]
    text = latest.read_text(encoding="utf-8", errors="ignore")
    m = _REPORT_DATE.search(latest.name)
    date = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else latest.name

    position = None
    pos_line = None
    for line in text.splitlines():
        if "仓" not in line:
            continue
        for pat, fmt in _POS_PATTERNS:
            mm = pat.search(line)
            if mm:
                position = fmt(mm)
                pos_line = line.strip()[:120]
                break
        if position:
            break

    # 关键要点摘录：包含量化标准位/结构的句子
    key_lines = []
    for line in text.splitlines():
        line = line.strip()
        if len(line) < 12 or line.startswith("#") or line.startswith("-") or line.startswith(">"):
            continue
        if any(k in line for k in ("钝化", "结构", "趋势", "仓位", "满仓", "成仓")):
            key_lines.append(line[:160])
        if len(key_lines) >= 6:
            break

    return {
        "found": True, "file": str(latest), "date": date,
        "position": position, "position_line": pos_line, "key_lines": key_lines,
    }
