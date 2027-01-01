# -*- coding: utf-8 -*-
"""大盘模块：关键指数结构状态 + 徐老师日报解析（仓位/要点）。"""
from __future__ import annotations

import re
from pathlib import Path

from .datasource import cached_kline, completed_days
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
            res = analyze(completed_days(df), name)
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
    df = completed_days(df)
    ch = duokong_channel(df["high"], df["low"], df["close"], dates=df.date,
                          short_span=short_span, long_span=long_span)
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


_REPORT_DATE = re.compile(r"(20\d{2})[.\-年]?(\d{1,2})[.\-月]?(\d{1,2})(?!\d)")
_CURRENT = re.compile(
    r"(?:(?:现在|目前|当前|今天收盘)(?:的)?(?:总)?仓位|我们现在是|我们目前是|^仓位[:：])"
    r"(?:是|为|在|[:：])?(满仓|空仓|半仓|(?:10|[0-9一二两三四五六七八九十])成仓?)(?![半多左右])"
)
_DAILY = re.compile(
    r"(?P<index>上证指数|深成指|深证成指|创业板指?数?|沪深300|上证50|中证500|中证1000|科创50)"
    r"(?:的|有|是|出现了|形成了)?日线(?:的|有|出现了|形成了)?"
    r"(?P<side>底部|顶部)?(?P<signal>钝化加[9九]|钝化|结构)"
)


def _observations(text: str) -> list[dict]:
    """只抽取可定位到明确指数、日线、方向的文字；不从涨跌、仓位或上下文猜测。"""
    observations = []
    for number, line in enumerate(text.splitlines(), 1):
        if line.startswith(("#", ">", "-")):
            continue
        for sentence in re.split(r"[。；;！]", re.sub(r"\s+", "", line)):
            for match in _DAILY.finditer(sentence):
                left, right = sentence[:match.start()], sentence[match.end():]
                if (re.search(r"如果|假如|假设|明天|昨天|可能|一旦|预计|万一|计划|之前|假使|比如|若|是否", left[-16:])
                        or re.match(r"消失|失效|的话|有可能|还没|没|不|吗|[?？]|加|和|级别|纠错|将|可能|会", right)):
                    continue
                name, side, signal = match.groups()
                if not side and signal != "结构":
                    continue
                name = {"深成指": "深证成指", "创业板": "创业板指", "创业板指数": "创业板指"}.get(name, name)
                observations.append({"name": name, "line": number, "text": match[0],
                                     "side": side, "signal": signal.replace("九", "9")})
    return observations


def compare_report(report: dict, indices: list[dict]) -> list[dict]:
    by_name = {row["name"]: row for row in indices}
    comparisons = []
    for obs in report.get("observations", []):
        row = by_name.get(obs["name"], {})
        result = "行情缺失或不同日"
        if row.get("asof") == report["date"] and not row.get("error"):
            bottom, top = row["bottom_status"], row["top_status"]
            side = obs["side"]
            states = [bottom] if side == "底部" else [top] if side == "顶部" else [bottom, top]
            if obs["signal"] == "结构":
                matched = any(status in ("70", "100") for status in states)
            else:
                matched = "dunhua" in states
                if obs["signal"] == "钝化加9":
                    matched = matched and row["td_text"] == ("底9" if side == "底部" else "顶9")
            result = "相符" if matched else "不符，复核原文"
        comparisons.append({"line": obs["line"], "text": obs["text"], "result": result})
    return comparisons


def _position(text: str) -> tuple[str | None, str | None]:
    evidence = {}
    for line in text.splitlines():
        if line.startswith(("#", ">", "-")):
            continue
        for sentence in re.split(r"[。！；;]", line):
            short = re.sub(r"[\s，,]", "", sentence)
            for match in _CURRENT.finditer(short):
                before = short[:match.start()]
                after = short[match.end():]
                if (re.search(r"如果|假如|假设|若|一旦|明天|昨天|之前|建议|比如|万一|突破|计划", before)
                        or re.match(r"吗|么|的话|[?？]|还是", after)):
                    continue
                evidence[match[1]] = short[max(0, match.start()-24):match.end()+42]
    return next(iter(evidence.items())) if len(evidence) == 1 else (None, None)


def latest_report(report_dir: Path) -> dict:
    """解析徐老师最新日报：日期 + 仓位 + 关键摘录。"""
    report_dir = Path(report_dir)
    if not report_dir.exists():
        return {"found": False, "error": f"日报目录不存在: {report_dir}", "dir": str(report_dir)}
    files = sorted(
        [f for f in report_dir.glob("*.md") if f.is_file() and _REPORT_DATE.search(f.name)],
        key=lambda f: tuple(map(int, _REPORT_DATE.search(f.name).groups())),
        reverse=True,
    )
    if not files:
        return {"found": False, "error": "没有带日期的日报", "dir": str(report_dir)}
    latest = files[0]
    text = latest.read_text(encoding="utf-8", errors="ignore")
    m = _REPORT_DATE.search(latest.name)
    date = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else latest.name

    position, pos_line = _position(text)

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
        "found": True, "file": str(latest), "name": latest.name, "date": date, "dir": str(report_dir),
        "position": position, "position_line": pos_line, "key_lines": key_lines,
        "observations": _observations(text),
    }
