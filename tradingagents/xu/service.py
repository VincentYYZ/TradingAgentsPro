# -*- coding: utf-8 -*-
"""徐老师选股业务层：大盘 / 板块 / 个股 / 持仓 / 日报 的聚合接口。

数据与引擎来自 tradingagents.xu（腾讯/新浪/申万直连 + 徐氏结构引擎），
与主分析链（AKShare 等 provider）相互独立、可并存。

缓存：进程内 memo（带 TTL，`memo_clear` 可清）+ `<cache>/kline/*.csv` 磁盘缓存。
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .datasource import (
    cached_kline,
    cut_asof,
    estimate_kline_count,
    fetch_kline,
    fetch_quotes,
    fetch_stock_list,
    to_tencent_symbol,
)
from .scan import build_universe, fwd_display, scan_universe, sector_summary, sim_display, simulate_rules
from .sector_index import quick_sector_curves, sector_curve
from .sectors import SW_L1_LIST, load_sw_cache, sw_cache_meta
from .xu_rules import analyze

TOKEN_SPLIT = re.compile(r"[\s,，;；、/|]+")
CODE_RE = re.compile(r"^(\d{6})(?:\.(?:SH|SZ|BJ))?$", re.I)
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# ---------------------------------------------------------------- 路径 / 配置 / 缓存
def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _cache_dir() -> Path:
    env = os.getenv("XU_CACHE_DIR", "").strip()
    return Path(env).expanduser() if env else _repo_root() / "data_cache_xu"


def _report_dir() -> Path:
    env = os.getenv("XU_REPORT_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    repo = _repo_root()
    for cand in (repo.parent / "徐老师" / "日报", repo.parent / "股票投资" / "徐老师" / "日报"):
        if cand.exists():
            return cand
    return repo.parent / "徐老师" / "日报"


def get_config() -> dict:
    """运行配置（环境变量可覆盖；供 scan/sector_index 等使用）。"""
    return {
        "data": {
            "kline_count": int(os.getenv("XU_KLINE_COUNT", "320") or 320),
            "kline_cache_hours": float(os.getenv("XU_KLINE_CACHE_HOURS", "6") or 6),
            "fetch_workers": int(os.getenv("XU_FETCH_WORKERS", "10") or 10),
        },
        "market": {
            "indices": [
                {"code": "sh000001", "name": "上证指数"},
                {"code": "sz399001", "name": "深证成指"},
                {"code": "sz399006", "name": "创业板指"},
            ],
        },
        "scan": {
            "quick_top_n": int(os.getenv("XU_QUICK_TOP_N", "40") or 40),
            "min_kline_bars": 120,
            "exclude_st": True,
            "exclude_star": True,
            "exclude_bj": True,
            "min_mktcap_yi": 30,
            "min_price": 2.0,
        },
    }


_MEMO: dict[str, tuple[float, object]] = {}


def _memo(key: str, fn, ttl: float = 300.0, force: bool = False):
    now = time.time()
    hit = _MEMO.get(key)
    if hit and not force and hit[0] > now:
        return hit[1]
    val = fn()
    _MEMO[key] = (now + ttl, val)
    return val


def memo_clear(prefix: str | None = None) -> int:
    keys = [k for k in _MEMO if not prefix or k.startswith(prefix)]
    for k in keys:
        _MEMO.pop(k, None)
    return len(keys)


# ---------------------------------------------------------------- token 解析 / 持仓清单
def parse_tokens(tokens) -> list[str]:
    """把「名称/代码混排」的输入拆成 token 列表（去重保序）。"""
    if tokens is None:
        return []
    if isinstance(tokens, str):
        raw = TOKEN_SPLIT.split(tokens)
    else:
        raw = [t for item in tokens for t in TOKEN_SPLIT.split(str(item))]
    out: list[str] = []
    for t in raw:
        t = t.strip()
        if t and t not in out:
            out.append(t)
    return out


def resolve_token(token: str, name_map: dict[str, str]) -> str | None:
    """token -> 6 位代码：6 位代码（可带 .SH/.SZ/.BJ）直取；名称精确/唯一包含匹配。"""
    t = str(token).strip()
    if not t:
        return None
    m = CODE_RE.match(t)
    if m:
        return m.group(1)
    if t.isdigit():
        return None  # 位数不足的数字不做前缀匹配
    if t in name_map:
        return name_map[t]
    hits = [c for n, c in name_map.items() if t in n]
    return hits[0] if len(hits) == 1 else None


def _name_maps(cache: Path) -> tuple[dict, dict]:
    lst = fetch_stock_list(cache)
    name_map, code_name = {}, {}
    if lst is not None and len(lst):
        for c, n in zip(lst["code"], lst["name"]):
            code = str(c).zfill(6)
            name = str(n).strip()
            if name and name not in name_map:
                name_map[name] = code
            code_name[code] = name
    return name_map, code_name


def saved_portfolio() -> dict:
    """读取服务端保存的持仓清单（<cache>/portfolio.json）。"""
    fp = _cache_dir() / "portfolio.json"
    if not fp.exists():
        return {"tokens": []}
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("tokens", [])
        return {"tokens": [str(t) for t in data]}
    except Exception:  # noqa: BLE001
        return {"tokens": []}


def save_portfolio(tokens, merge: bool = True) -> dict:
    """保存持仓清单：merge=True 合并去重；merge=False 替换。token 归一化为 6 位代码。"""
    cache = _cache_dir()
    name_map, _ = _name_maps(cache)
    codes: list[str] = []
    for t in parse_tokens(tokens):
        code = resolve_token(t, name_map)
        if code and code not in codes:
            codes.append(code)
    if merge:
        merged = saved_portfolio()["tokens"]
        for c in codes:
            if c not in merged:
                merged.append(c)
        codes = merged
    cache.mkdir(parents=True, exist_ok=True)
    (_cache_dir() / "portfolio.json").write_text(
        json.dumps(codes, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return {"tokens": codes}


def _norm_asof(asof) -> str | None:
    """回测截止日校验：空 -> None；非法格式 -> ValueError。"""
    if asof is None:
        return None
    s = str(asof).strip()
    if not s:
        return None
    if not DATE_RE.match(s):
        raise ValueError(f"asof 格式不正确：{asof}（应为 YYYY-MM-DD）")
    try:
        ts = pd.Timestamp(s)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"asof 格式不正确：{asof}（应为 YYYY-MM-DD）") from e
    return ts.strftime("%Y-%m-%d")


# ---------------------------------------------------------------- 大盘 / 日报
_REPORT_DATE = re.compile(r"(20\d{2})[.\-年](\d{1,2})[.\-月](\d{1,2})")
_POS_PATTERNS = [
    (re.compile(r"([0-9一二三四五六七八九十])成仓"), lambda m: f"{m.group(1)}成仓"),
    (re.compile(r"满仓"), lambda m: "满仓"),
    (re.compile(r"空仓"), lambda m: "空仓"),
    (re.compile(r"半仓"), lambda m: "半仓"),
]


def latest_report(report_dir: Path | None = None) -> dict:
    """解析徐老师最新日报：日期 + 仓位 + 关键摘录。"""
    report_dir = Path(report_dir) if report_dir else _report_dir()
    if not report_dir.exists():
        return {"found": False, "error": f"日报目录不存在: {report_dir}", "dir": str(report_dir)}
    files = sorted(
        [f for f in report_dir.glob("*.md") if f.is_file()],
        key=lambda f: (_REPORT_DATE.search(f.name).groups() if _REPORT_DATE.search(f.name) else ("0", "0", "0")),
        reverse=True,
    )
    if not files:
        return {"found": False, "error": "日报目录里没有 .md 文件", "dir": str(report_dir)}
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
        "found": True, "file": str(latest), "name": latest.name, "date": date,
        "position": position, "position_line": pos_line, "key_lines": key_lines,
        "dir": str(report_dir),
    }


def _index_payload(cfg: dict, cache: Path, item: dict, force: bool = False) -> dict:
    count = cfg["data"]["kline_count"]
    hours = cfg["data"]["kline_cache_hours"]
    df = cached_kline(item["code"], "day", count, cache / "kline", cache_hours=hours, force=force)
    res = analyze(df, item["name"])
    ch = res["channel"]
    return {
        "code": item["code"], "name": item["name"], "asof": res["asof"], "close": res["close"],
        "pct": res["pct"], "dif": res["dif"], "dea": res["dea"], "bar": res["bar"],
        "bottom_status": res["bottom"]["status"], "bottom_label": res["bottom"]["label"],
        "top_status": res["top"]["status"], "level": res["bottom"].get("level"),
        "fail_line": res["bottom"].get("fail_line"), "correction_line": res["bottom"].get("correction_line"),
        "td_text": res["td_text"], "trend_text": res["trend_short"], "trend_state": res["trend_state"],
        "channel": ch, "position": ch["position"],
        "advice": res["advice"], "verdict": res["verdict"],
    }


def market_snapshot(force: bool = False) -> dict:
    """大盘：三指数结构状态 + 徐老师日报仓位 + 多空通道（仿交易师口径）。"""
    cfg = get_config()
    cache = _cache_dir()

    def _build():
        indices = []
        for item in cfg["market"]["indices"]:
            try:
                indices.append(_index_payload(cfg, cache, item, force=force))
            except Exception as e:  # noqa: BLE001
                indices.append({"code": item["code"], "name": item["name"], "error": str(e)})
        report = latest_report()
        return {
            "indices": indices,
            "report": report,
            "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

    return _memo("market", _build, ttl=300.0, force=force)


# ---------------------------------------------------------------- 板块
def sector_catalog(force: bool = False) -> dict:
    """申万 31 个一级行业列表 + 缓存状态。"""
    cache = _cache_dir()
    meta = sw_cache_meta(cache)
    return {
        "industries": SW_L1_LIST,
        "count": len(SW_L1_LIST),
        "cache": meta,
        "cache_dir": str(cache),
    }


def sector_scan(industry: str, top_n: int = 40, asof: str | None = None, fwd_days: int = 0,
                simulate: bool = False, force: bool = False) -> dict:
    """单行业结构扫描：成分股明细 + 统计 + 第一梯队（100%/70%）+ 第二梯队（钝化）。"""
    cfg = get_config()
    cache = _cache_dir()
    asof = _norm_asof(asof)
    if force:
        memo_clear("sector_scan")

    def _build():
        uni = build_universe(cfg, cache, industry=industry, top_n=top_n)
        results = scan_universe(uni, cfg, cache, asof=asof, fwd_days=fwd_days, simulate=simulate)
        rows = []
        for r in results:
            b, t, ch = r["bottom"], r["top"], r["channel"]
            row = {
                "code": r["code"], "name": r["name"], "close": r["close"], "pct": r["pct"],
                "asof": r["asof"], "mktcap": r.get("mktcap"),
                "bottom_status": b["status"], "bottom_label": b["label"], "top_status": t["status"],
                "structure_path": r["structure_path"], "trend_path": r["trend_path"],
                "active_path": r["active_path"], "level": b.get("level"),
                "fail_line": b.get("fail_line"), "correction_line": b.get("correction_line"),
                "td_text": r["td_text"], "trend_state": r["trend_state"], "trend_text": r["trend_short"],
                "position": ch["position"], "short_state": ch["short"]["state"],
                "long_state": ch["long"]["state"], "advice": r["advice"], "verdict": r["verdict"],
                "dif": r["dif"], "bar_color": r["bar_color"], "vol_ratio": r["vol_ratio_5_20"],
                "above20": r["above20"], "above60": r["above60"],
            }
            if "fwd" in r:
                cell, detail = fwd_display(r["fwd"])
                row["fwd_text"], row["fwd_detail"] = cell, detail
            if "sim" in r:
                cell, detail = sim_display(r["sim"])
                row["sim"], row["sim_text"], row["sim_detail"] = r["sim"], cell, detail
            rows.append(row)
        counts = {}
        for row in rows:
            counts[row["bottom_status"]] = counts.get(row["bottom_status"], 0) + 1
        first_tier = [r for r in rows if r["bottom_status"] in ("100", "70")]
        second_tier = [r for r in rows if r["bottom_status"] == "dunhua"]
        return {
            "industry": industry, "top_n": top_n, "asof": asof, "fwd_days": fwd_days,
            "simulate": bool(simulate), "count": len(rows), "rows": rows,
            "stats": counts, "first_tier": first_tier, "second_tier": second_tier,
            "members": int(len(uni)),
            "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

    return _memo(f"sector_scan:{industry}:{top_n}:{asof}:{fwd_days}:{simulate}", _build,
                 ttl=600.0, force=force)


def sector_curve_payload(industry: str, top_n: int | None = None, asof: str | None = None,
                         force: bool = False) -> dict:
    """板块等权合成曲线（收盘/MA20/MA60）+ 板块自身结构状态。"""
    cfg = get_config()
    cache = _cache_dir()
    asof = _norm_asof(asof)
    top_n = top_n or cfg["scan"]["quick_top_n"]

    def _build():
        res = sector_curve(cfg, cache, industry, bars=260, top_n=top_n, asof=asof)
        if res.get("error"):
            return {"industry": industry, "error": res["error"]}
        idx = res["index"]
        tail = idx.tail(260)
        curve = [
            {"date": str(d)[:10],
             "close": None if pd.isna(c) else round(float(c), 2),
             "ma20": None if pd.isna(m20) else round(float(m20), 2),
             "ma60": None if pd.isna(m60) else round(float(m60), 2)}
            for d, c, m20, m60 in zip(tail["date"], tail["close"], tail["ma20"], tail["ma60"])
        ]
        return {
            "industry": industry, "members": res.get("members"), "breadth": res.get("breadth"),
            "pct5": res.get("pct5"), "pct20": res.get("pct20"), "asof": res.get("asof"),
            "close": res.get("close"), "verdict": res.get("verdict"),
            "bottom_status": res["bottom"]["status"], "bottom_label": res["bottom"]["label"],
            "top_status": res["top"]["status"], "position": res["channel"]["position"],
            "trend_text": res["trend_short"], "td_text": res["td_text"], "advice": res["advice"],
            "level": res["bottom"].get("level"), "fail_line": res["bottom"].get("fail_line"),
            "correction_line": res["bottom"].get("correction_line"),
            "ref": res["bottom"].get("ref"), "floor": res["bottom"].get("floor"),
            "curve": curve,
        }

    return _memo(f"sector_curve:{industry}:{top_n}:{asof}", _build, ttl=600.0, force=force)


def sector_candles(industry: str, top_n: int | None = None, bars: int = 160) -> dict:
    """板块等权合成指数的 K 线（OHLCV）。"""
    cfg = get_config()
    cache = _cache_dir()
    top_n = top_n or cfg["scan"]["quick_top_n"]
    res = sector_curve(cfg, cache, industry, bars=max(60, int(bars)), top_n=top_n)
    if res.get("error"):
        return {"industry": industry, "error": res["error"]}
    idx = res["index"].tail(max(60, int(bars)))
    candles = [
        {"date": str(d)[:10], "open": round(float(o), 2), "high": round(float(h), 2),
         "low": round(float(l), 2), "close": round(float(c), 2), "volume": float(v)}
        for d, o, h, l, c, v in zip(idx["date"], idx["open"], idx["high"], idx["low"],
                                     idx["close"], idx["volume"])
    ]
    return {"industry": industry, "members": res.get("members"), "bars": len(candles),
            "candles": candles, "verdict": res.get("verdict")}


def sectors_overview(top_n: int | None = None, force: bool = False) -> dict:
    """板块概览：31 个申万一级行业的「板块自身」数据（等权合成指数 + 徐氏引擎）。"""
    cfg = get_config()
    cache = _cache_dir()
    top_n = top_n or cfg["scan"]["quick_top_n"]

    def _build():
        data = quick_sector_curves(cfg, cache, SW_L1_LIST, top_n=top_n, bars=260, force=force)
        rows = []
        for ind in SW_L1_LIST:
            it = data.get(ind)
            if not it:
                rows.append({"industry": ind, "error": "无数据（成分股不足）"})
                continue
            rows.append({
                "industry": ind, "close": it.get("close"), "pct5": it.get("pct5"),
                "pct20": it.get("pct20"), "breadth": it.get("breadth"), "members": it.get("members"),
                "bottom_status": it.get("bottom_status"), "bottom_label": it.get("bottom_label"),
                "top_status": it.get("top_status"), "position": it.get("position"),
                "trend_text": it.get("trend_text"), "td_text": it.get("td_text"),
                "advice": it.get("advice"), "verdict": it.get("verdict"), "asof": it.get("asof"),
            })
        return {"count": len(rows), "rows": rows, "top_n": top_n,
                "updated": time.strftime("%Y-%m-%d %H:%M:%S")}

    return _memo(f"sectors_overview:{top_n}", _build, ttl=600.0, force=force)


def quick_curves_payload(industries: list[str] | None = None, top_n: int = 40,
                         force: bool = False) -> dict:
    """各行业板块曲线对比（近 120 日归一）。"""
    cfg = get_config()
    cache = _cache_dir()
    inds = industries or SW_L1_LIST

    def _build():
        data = quick_sector_curves(cfg, cache, inds, top_n=top_n, bars=260, force=force)
        curves = []
        for ind in inds:
            it = data.get(ind)
            if not it or it.get("index") is None:
                continue
            idx = it["index"].tail(120)
            if not len(idx):
                continue
            base = float(idx["close"].iloc[0]) or 1.0
            points = [{"date": str(d)[:10], "value": round(float(c) / base * 100, 2)}
                      for d, c in zip(idx["date"], idx["close"])]
            curves.append({"industry": ind, "points": points, "pct20": it.get("pct20"),
                           "bottom_status": it.get("bottom_status")})
        return {"curves": curves, "count": len(curves), "top_n": top_n}

    return _memo(f"quick_curves:{','.join(inds)}:{top_n}", _build, ttl=600.0, force=force)


def market_scan(industries: list[str] | None = None, top_n: int = 40, force: bool = False) -> dict:
    """全市场（或指定行业）买点扫描：行业汇总 + 第一梯队（100%/70%）+ 第二梯队（钝化）。"""
    cfg = get_config()
    cache = _cache_dir()
    inds = industries or SW_L1_LIST
    if force:
        memo_clear("market_scan")

    def _build():
        rows: list[dict] = []
        for ind in inds:
            try:
                uni = build_universe(cfg, cache, industry=ind, top_n=top_n)
                if uni.empty:
                    continue
                results = scan_universe(uni, cfg, cache)
            except Exception:  # noqa: BLE001
                continue
            for r in results:
                b, ch = r["bottom"], r["channel"]
                rows.append({
                    "code": r["code"], "name": r["name"], "industry": ind,
                    "close": r["close"], "pct": r["pct"], "asof": r["asof"],
                    "mktcap": r.get("mktcap"),
                    "bottom_status": b["status"], "bottom_label": b["label"],
                    "top_status": r["top"]["status"], "level": b.get("level"),
                    "correction_line": b.get("correction_line"), "fail_line": b.get("fail_line"),
                    "td_text": r["td_text"], "trend_state": r["trend_state"],
                    "trend_text": r["trend_short"], "position": ch["position"],
                    "advice": r["advice"], "verdict": r["verdict"],
                    "active_path": r["active_path"],
                })
        counts: dict[str, int] = {}
        for row in rows:
            counts[row["bottom_status"]] = counts.get(row["bottom_status"], 0) + 1
        summary = []
        for ind in inds:
            grp = [r for r in rows if r["industry"] == ind]
            if not grp:
                continue
            c100 = sum(1 for r in grp if r["bottom_status"] == "100")
            c70 = sum(1 for r in grp if r["bottom_status"] == "70")
            cdh = sum(1 for r in grp if r["bottom_status"] == "dunhua")
            up = [r for r in grp if r["bottom_status"] in ("100", "70")]
            lead = max(up, key=lambda r: r["pct"])["name"] if up else "—"
            summary.append({"industry": ind, "total": len(grp), "s100": c100, "s70": c70,
                            "dunhua": cdh, "lead": lead})
        summary.sort(key=lambda x: (-x["s100"], -x["s70"], -x["dunhua"]))
        first_tier = [r for r in rows if r["bottom_status"] in ("100", "70")]
        second_tier = [r for r in rows if r["bottom_status"] == "dunhua"]
        return {
            "industries": inds, "top_n": top_n, "count": len(rows), "rows": rows,
            "stats": counts, "summary": summary,
            "first_tier": first_tier, "second_tier": second_tier,
            "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

    return _memo(f"market_scan:{','.join(inds)}:{top_n}", _build, ttl=900.0, force=force)


# ---------------------------------------------------------------- 个股 / 持仓
def _stock_payload(cfg: dict, cache: Path, code: str, name: str | None = None,
                   asof: str | None = None, fwd_days: int = 0, simulate: bool = False,
                   force: bool = False, min_bars: int = 60) -> dict | None:
    count = cfg["data"]["kline_count"]
    hours = cfg["data"]["kline_cache_hours"]
    if asof:
        count = estimate_kline_count(asof, count)
    sym = to_tencent_symbol(code)
    df = cached_kline(sym, "day", count, cache / "kline", cache_hours=hours, force=force,
                      min_rows=(120 if asof else None))
    if df is None or len(df) < min_bars:
        return None
    sub = cut_asof(df, asof) if asof else df
    if sub is None or len(sub) < min_bars:
        return None
    res = analyze(sub.reset_index(drop=True), name or code, code)
    payload = {
        "code": code, "name": res["name"], "asof": res["asof"], "close": res["close"],
        "pct": res["pct"], "dif": res["dif"], "dea": res["dea"], "bar": res["bar"],
        "bar_color": res["bar_color"], "dif_sig2": res["dif_sig2"],
        "ma": res["ma"], "bull": res["bull"], "above20": res["above20"], "above60": res["above60"],
        "vol_ratio_5_20": res["vol_ratio_5_20"],
        "bottom": res["bottom"], "top": res["top"],
        "bottom_status": res["bottom"]["status"], "bottom_label": res["bottom"]["label"],
        "top_status": res["top"]["status"], "level": res["bottom"].get("level"),
        "fail_line": res["bottom"].get("fail_line"), "fail_line2": res["bottom"].get("fail_line2"),
        "correction_line": res["bottom"].get("correction_line"),
        "td_bottom": res["td_bottom"], "td_top": res["td_top"], "td_text": res["td_text"],
        "last_low": res["last_low"], "last_high": res["last_high"], "rebound_box": res["rebound_box"],
        "channel": res["channel"], "trend_state": res["trend_state"],
        "trend_short": res["trend_short"], "trend_text": res["trend_short"],
        "short_state": res["channel"]["short"]["state"], "long_state": res["channel"]["long"]["state"],
        "position": res["channel"]["position"],
        "structure_path": res["structure_path"], "trend_path": res["trend_path"],
        "active_path": res["active_path"], "advice": res["advice"], "verdict": res["verdict"],
        "index": [
            {"date": str(d)[:10], "close": round(float(c), 2)}
            for d, c in zip(sub.tail(250)["date"], sub.tail(250)["close"])
        ],
    }
    if fwd_days:
        from .scan import forward_test
        fwd = forward_test(sub, df, res, fwd_days)
        payload["fwd"] = fwd
        payload["fwd_text"], payload["fwd_detail"] = fwd_display(fwd)
    if simulate:
        sim = simulate_rules(df, len(sub) - 1, horizon=60)
        payload["sim"] = sim
        payload["sim_text"], payload["sim_detail"] = sim_display(sim)
    return payload


def stock_analysis(code: str, force: bool = False) -> dict:
    """个股徐氏结构全量分析（钝化/70%/100%/纠错/九转/均线/反弹框）。"""
    cfg = get_config()
    cache = _cache_dir()
    if force:
        memo_clear("stock")
    code = str(code).strip()
    if not CODE_RE.match(code):
        raise ValueError(f"代码格式不正确：{code}")

    def _build():
        _, code_name = _name_maps(cache)
        code6 = CODE_RE.match(code).group(1)  # type: ignore[union-attr]
        payload = _stock_payload(cfg, cache, code6, name=code_name.get(code6), force=force)
        if payload is None:
            return {"code": code6, "error": "K线数据不足"}
        try:
            quotes = fetch_quotes([to_tencent_symbol(code6)])
            q = quotes.get(to_tencent_symbol(code6))
            if q:
                payload["realtime"] = {"price": q.get("price"), "pct": q.get("pct"),
                                       "name": q.get("name"), "time": q.get("time")}
        except Exception:  # noqa: BLE001
            pass
        try:
            sw = load_sw_cache(cache)
            payload["industry"] = sw.get(code6)
        except Exception:  # noqa: BLE001
            payload["industry"] = None
        return payload

    return _memo(f"stock:{code}", _build, ttl=300.0, force=force)


def portfolio_analysis(tokens, asof: str | None = None, fwd_days: int = 0,
                       simulate: bool = False, force: bool = False) -> dict:
    """我的持仓：多只股票（名称/代码混排）→ 逐只徐氏指标汇总（支持 asof/fwd_days/simulate）。"""
    cfg = get_config()
    cache = _cache_dir()
    asof = _norm_asof(asof)
    name_map, code_name = _name_maps(cache)
    try:
        sw = load_sw_cache(cache)
    except Exception:  # noqa: BLE001
        sw = {}

    items: list[dict] = []
    unresolved: list[str] = []
    codes: list[str] = []
    for t in parse_tokens(tokens):
        code = resolve_token(t, name_map)
        if not code:
            unresolved.append(t)
            continue
        if code not in codes:
            codes.append(code)

    quotes: dict = {}
    try:
        quotes = fetch_quotes([to_tencent_symbol(c) for c in codes]) if codes else {}
    except Exception:  # noqa: BLE001
        quotes = {}

    for code in codes:
        try:
            payload = _stock_payload(cfg, cache, code, name=code_name.get(code), asof=asof,
                                     fwd_days=fwd_days, simulate=simulate, force=force)
        except Exception as e:  # noqa: BLE001
            payload = {"code": code, "error": str(e)}
        if payload is None:
            payload = {"code": code, "name": code_name.get(code, code), "error": "K线数据不足"}
        payload["industry"] = sw.get(code)
        q = quotes.get(to_tencent_symbol(code))
        if q:
            payload["realtime"] = {"price": q.get("price"), "pct": q.get("pct"),
                                   "name": q.get("name"), "time": q.get("time")}
            if payload.get("close") is not None:
                payload["pct"] = q.get("pct", payload.get("pct"))
        items.append(payload)

    return {
        "count": len(items), "unresolved": unresolved, "items": items,
        "asof": asof, "fwd_days": fwd_days, "simulate": bool(simulate),
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
