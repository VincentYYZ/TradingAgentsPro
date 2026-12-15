# -*- coding: utf-8 -*-
"""徐老师选股业务层：配置（环境变量）、进程内 TTL 缓存、面向 API 的高层函数。

环境变量（均可选）：
  XU_CACHE_DIR          K线/行业缓存目录（默认 <repo>/data_cache_xu）
  XU_REPORT_DIR         徐老师日报目录（默认 <Learning>/徐老师/日报）
  XU_QUICK_TOP_N        快速扫描每行业取市值前 N（默认 40）
  XU_FETCH_WORKERS      并发抓取线程数（默认 10）
  XU_KLINE_CACHE_HOURS  K线缓存有效小时数（默认 6）
  XU_KLINE_COUNT        拉取K线根数（默认 320）
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .datasource import (cached_kline, cut_asof, estimate_kline_count, fetch_quotes,
                         fetch_stock_list, to_tencent_symbol)
from .indicators import channel_trend_text
from .market import latest_report, market_overview, trend_proxy
from .scan import (build_universe, forward_test, fwd_display, results_to_df, scan_all_sectors,
                   scan_universe, sector_summary, sim_display, simulate_rules)
from .sector_index import quick_sector_curves, sector_curve
from .sectors import SW_L1_LIST, build_sw_cache, load_sw_cache, sw_cache_meta
from .xu_rules import analyze

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def get_config() -> dict:
    return {
        "data": {
            "cache_dir": os.environ.get("XU_CACHE_DIR", str(_REPO_ROOT / "data_cache_xu")),
            "kline_count": int(os.environ.get("XU_KLINE_COUNT", "320")),
            "report_dir": os.environ.get("XU_REPORT_DIR", str(_REPO_ROOT.parent / "徐老师" / "日报")),
            "request_timeout": 15,
            "fetch_workers": int(os.environ.get("XU_FETCH_WORKERS", "10")),
            "kline_cache_hours": float(os.environ.get("XU_KLINE_CACHE_HOURS", "6")),
        },
        "market": {
            "indices": [
                {"code": "sh000001", "name": "上证指数"},
                {"code": "sz399001", "name": "深证成指"},
                {"code": "sz399006", "name": "创业板指"},
            ],
            "channel_short": 25,
            "channel_long": 90,
        },
        "scan": {
            "quick_top_n": int(os.environ.get("XU_QUICK_TOP_N", "40")),
            "min_mktcap_yi": 30,
            "exclude_st": True,
            "exclude_star": True,
            "exclude_bj": True,
            "min_price": 2.0,
            "min_kline_bars": 120,
        },
    }


def _cache_dir() -> Path:
    p = Path(get_config()["data"]["cache_dir"])
    p.mkdir(parents=True, exist_ok=True)
    return p


# ---------------------------------------------------------------- JSON 序列化
def jsonable(obj):
    """把 numpy / pandas / NaN 等转成可 JSON 序列化的纯 Python 对象。"""
    if obj is None or isinstance(obj, (str, bool, int)):
        return obj
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        v = float(obj)
        return None if (math.isnan(v) or math.isinf(v)) else v
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, pd.Timestamp):
        return obj.strftime("%Y-%m-%d")
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [jsonable(v) for v in obj]
    if isinstance(obj, pd.DataFrame):
        return jsonable(obj.to_dict(orient="records"))
    if isinstance(obj, pd.Series):
        return jsonable(obj.tolist())
    return str(obj)


# ---------------------------------------------------------------- 进程内 TTL 缓存
_MEMO: dict[str, tuple[float, object]] = {}
_MEMO_LOCK = threading.Lock()


def _memo(key: str, ttl: float, fn, force: bool = False):
    now = time.time()
    with _MEMO_LOCK:
        hit = _MEMO.get(key)
        if hit and not force and now - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _MEMO_LOCK:
        _MEMO[key] = (time.time(), val)
    return val


def memo_clear(prefix: str | None = None) -> int:
    with _MEMO_LOCK:
        keys = [k for k in _MEMO if prefix is None or k.startswith(prefix)]
        for k in keys:
            _MEMO.pop(k, None)
    return len(keys)


# ---------------------------------------------------------------- 高层函数
def market_snapshot(force: bool = False) -> dict:
    """大盘：三指数结构状态 + 日报仓位 + 多空通道（仿交易师口径）。"""
    cfg = get_config()
    cache = _cache_dir()
    data = _memo("market", 300, lambda: {
        "indices": market_overview(cfg, cache, force=force),
        "report": latest_report(Path(cfg["data"]["report_dir"])),
        "trend": trend_proxy(cfg, cache),
    }, force=force)
    out = jsonable(data)
    # 精简输出（去掉大字段）
    for item in out.get("indices", []):
        for side in ("bottom", "top"):
            if isinstance(item.get(side), dict):
                item[side].pop("tried", None)
    return out


def sector_catalog(force: bool = False) -> dict:
    cfg = get_config()
    cache = _cache_dir()
    if force:
        build_sw_cache(cache, force=True)
    sw = load_sw_cache(cache)
    meta = sw_cache_meta(cache)
    counts: dict[str, int] = {}
    for v in sw.values():
        counts[v] = counts.get(v, 0) + 1
    return {
        "industries": [{"name": n, "count": counts.get(n, 0)} for n in SW_L1_LIST],
        "sw_cache": meta,
    }


_ASOF_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _norm_asof(asof: str | None) -> str | None:
    """校验回测截止日：YYYY-MM-DD，空值返回 None。"""
    if not asof:
        return None
    s = str(asof).strip()[:10]
    if not _ASOF_RE.match(s):
        raise ValueError("asof 需为 YYYY-MM-DD 格式")
    return s


def sector_scan(industry: str, top_n: int | None = None, asof: str | None = None,
                fwd_days: int = 0, simulate: bool = False, force: bool = False) -> dict:
    """单行业扫描：成分股结构明细 + 统计。

    asof: 回测截止日；fwd_days: 截止日后 N 日的表现（回测列）；simulate: 按规则链模拟（规则模拟列）。
    """
    cfg = get_config()
    cache = _cache_dir()
    asof = _norm_asof(asof)
    fwd_days = max(0, min(int(fwd_days or 0), 60))
    top_n = int(top_n or cfg["scan"]["quick_top_n"])
    key = f"sector:{industry}:{top_n}:{asof or 'latest'}:{fwd_days}:{int(bool(simulate))}"

    def _run():
        uni = build_universe(cfg, cache, industry=industry, top_n=top_n)
        if uni.empty:
            return {"industry": industry, "error": "该行业没有满足条件的成分股"}
        results = scan_universe(uni, cfg, cache, asof=asof, fwd_days=fwd_days, simulate=simulate)
        if not results:
            msg = "该行业没有满足条件的成分股"
            if asof:
                msg = f"截止 {asof} 无可用结果（K线不足或超出可取范围）"
            return {"industry": industry, "error": msg}
        df = results_to_df(results)
        counts = df["底部结构"].value_counts().to_dict() if len(df) else {}
        top_struct = df[df["底部结构"].isin(["100%", "70%"])].to_dict("records") if len(df) else []
        return {
            "industry": industry,
            "asof": results[0]["asof"] if results else None,
            "count": len(results),
            "counts": counts,
            "rows": df.to_dict("records") if len(df) else [],
            "first_tier": top_struct,
        }

    return jsonable(_memo(key, 300, _run, force=force))


def sector_curve_payload(industry: str, top_n: int | None = None, asof: str | None = None,
                         force: bool = False) -> dict:
    """板块曲线：等权合成指数（收盘/MA20/MA60）+ 板块结构状态。asof: 回测截止日。"""
    cfg = get_config()
    cache = _cache_dir()
    asof = _norm_asof(asof)
    top_n = int(top_n) if top_n else None
    key = f"curve:{industry}:{top_n}:{asof or 'latest'}"

    def _run():
        res = sector_curve(cfg, cache, industry, top_n=top_n, asof=asof)
        if res.get("error"):
            return {"industry": industry, "error": res["error"]}
        idx = res["index"].tail(160)
        return {
            "industry": industry,
            "asof": res["asof"],
            "members": res["members"],
            "pct5": res["pct5"],
            "pct20": res["pct20"],
            "breadth": res["breadth"],
            "structure": {
                "status": res["bottom"]["status"],
                "label": res["bottom"]["label"],
                "fail_line": res["bottom"].get("fail_line"),
                "dif": res["dif"],
                "level": res["bottom"].get("level"),
                "verdict": res["verdict"],
            },
            "dates": [d.strftime("%Y-%m-%d") for d in idx["date"]],
            "close": [round(float(v), 2) for v in idx["close"]],
            "ma20": [None if pd.isna(v) else round(float(v), 2) for v in idx["ma20"]],
            "ma60": [None if pd.isna(v) else round(float(v), 2) for v in idx["ma60"]],
        }

    return jsonable(_memo(key, 300, _run, force=force))


def stock_analysis(code: str, force: bool = False, asof: str | None = None,
                   fwd_days: int = 0, simulate: bool = False) -> dict:
    """个股徐氏结构全量分析。支持股票名称或 6 位代码；asof: 回测截止日；fwd_days: 截止日后 N 日表现；simulate: 规则模拟。"""
    cfg = get_config()
    cache = _cache_dir()
    token = str(code).strip()
    resolved = resolve_token(token, _name_map(cache)) if token else None
    if not resolved:
        raise ValueError(f"无法解析「{token}」：请输入股票名称（如 比亚迪）或 6 位代码（如 002594）")
    code = resolved
    asof = _norm_asof(asof)
    fwd_days = max(0, min(int(fwd_days or 0), 60))
    key = f"stock:{code}:{asof or 'latest'}:{fwd_days}:{int(bool(simulate))}"

    def _run():
        sym = to_tencent_symbol(code)
        count = estimate_kline_count(asof, cfg["data"]["kline_count"], warmup=220)
        df_full = cached_kline(sym, "day", count, cache / "kline",
                               cache_hours=cfg["data"].get("kline_cache_hours", 6), force=force,
                               min_rows=count if asof else None)
        df = cut_asof(df_full, asof)
        name = code
        try:
            q = fetch_quotes([sym]).get(sym, {})
            name = q.get("name", code)
        except Exception:  # noqa: BLE001
            pass
        res = analyze(df, name=name, code=code)
        res["bottom"].pop("tried", None)
        res["top"].pop("tried", None)
        res["trend"] = _trend_block(res)
        res["paths"] = _dual_path(res, res["trend"])
        if fwd_days and df is not None and df_full is not None and len(df) < len(df_full):
            res["fwd"] = forward_test(df, df_full, res, fwd_days)
        if simulate and df is not None and df_full is not None and len(df) < len(df_full):
            res["sim"] = simulate_rules(df_full.reset_index(drop=True), len(df) - 1, horizon=60)
        return res

    return jsonable(_memo(key, 120, _run, force=force))


def market_scan(industries: list[str] | None = None, top_n: int | None = None,
                force: bool = False) -> dict:
    """全市场（或指定行业）买点扫描：行业汇总 + 全部明细。"""
    cfg = get_config()
    cache = _cache_dir()
    top_n = int(top_n or cfg["scan"]["quick_top_n"])
    inds = industries or None
    key = f"scan:{','.join(inds) if inds else 'all'}:{top_n}"

    def _run():
        summary, results = scan_all_sectors(cfg, cache, industries=inds, top_n=top_n)
        df = results_to_df(results)
        first = df[df["底部结构"].isin(["100%", "70%"])] if len(df) else df
        dunhua = df[df["底部结构"] == "钝化"] if len(df) else df
        return {
            "count": len(results),
            "summary": summary.to_dict("records") if len(summary) else [],
            "first_tier": first.to_dict("records") if len(first) else [],
            "dunhua": dunhua.to_dict("records") if len(dunhua) else [],
        }

    return jsonable(_memo(key, 600, _run, force=force))


def quick_curves_payload(industries: list[str] | None = None, top_n: int | None = None,
                         force: bool = False) -> dict:
    """各行业板块曲线对比（近 120 日归一）。"""
    cfg = get_config()
    cache = _cache_dir()
    top_n = int(top_n or cfg["scan"]["quick_top_n"])
    inds = industries or SW_L1_LIST
    key = f"curves:{','.join(inds)}:{top_n}"

    def _run():
        curves = quick_sector_curves(cfg, cache, inds, top_n=top_n)
        series, rows = {}, []
        for ind, c in curves.items():
            idx = c["index"].set_index("date")["close"].tail(120)
            if len(idx) > 5:
                norm = idx / idx.iloc[0] * 100
                series[ind] = {d.strftime("%Y-%m-%d"): round(float(v), 2) for d, v in norm.items()}
            rows.append({
                "industry": ind, "members": c["members"], "pct5": c["pct5"],
                "pct20": c["pct20"], "breadth": c["breadth"],
                "structure": c["bottom_label"],
            })
        return {"series": series, "rows": rows}

    return jsonable(_memo(key, 600, _run, force=force))


def sector_candles(industry: str, top_n: int | None = None, bars: int = 160) -> dict:
    """板块等权合成指数的 K 线（OHLCV，供 K线图复用）。"""
    cfg = get_config()
    cache = _cache_dir()
    top_n = int(top_n) if top_n else None
    bars = max(60, min(int(bars), 400))
    key = f"candles:{industry}:{top_n}:{bars}"

    def _run():
        res = sector_curve(cfg, cache, industry, top_n=top_n)
        if res.get("error"):
            return {"industry": industry, "error": res["error"]}
        idx = res["index"].tail(bars)
        candles, prev_close = [], None
        for _, row in idx.iterrows():
            close = round(float(row["close"]), 2)
            candles.append({
                "date": row["date"].strftime("%Y-%m-%d"),
                "open": round(float(row["open"]), 2),
                "high": round(float(row["high"]), 2),
                "low": round(float(row["low"]), 2),
                "close": close,
                "volume": round(float(row["volume"]), 0),
                "change": None if prev_close is None else round(close - prev_close, 2),
                "change_percent": None if not prev_close else round((close / prev_close - 1) * 100, 2),
            })
            prev_close = close
        return {"industry": industry, "asof": res["asof"], "members": res["members"],
                "pct5": res.get("pct5"), "pct20": res.get("pct20"), "candles": candles}

    return jsonable(_memo(key, 600, _run))


def sectors_overview(top_n: int | None = None, force: bool = False) -> dict:
    """板块概览：31 个申万一级行业的「板块自身」数据（等权合成指数 + 徐氏引擎，不看个股）。"""
    cfg = get_config()
    cache = _cache_dir()
    top_n = int(top_n or cfg["scan"]["quick_top_n"])
    key = f"sectors-overview:{top_n}"

    def _run():
        curves = quick_sector_curves(cfg, cache, SW_L1_LIST, top_n=top_n)
        rows = []
        for ind in SW_L1_LIST:
            c = curves.get(ind)
            if not c:
                rows.append({"industry": ind, "error": "无数据（成分不足）"})
                continue
            rows.append({
                "industry": ind,
                "members": c["members"],
                "close": c.get("close"),
                "pct5": c["pct5"], "pct20": c["pct20"], "breadth": c["breadth"],
                "bottom_status": c["bottom_status"], "bottom_label": c["bottom_label"],
                "top_status": c.get("top_status"),
                "trend_text": c.get("trend_text"), "position": c.get("position"),
                "td_text": c.get("td_text"), "advice": c.get("advice"),
                "verdict": c.get("verdict"), "asof": c.get("asof"),
            })
        order = {"100": 0, "70": 1, "dunhua": 2, "idle": 3, "invalid": 4, "none": 5}
        rows.sort(key=lambda r: (order.get(r.get("bottom_status"), 9), -(r.get("pct5") or -999)))
        return {"rows": rows, "count": len(rows), "top_n": top_n}

    return jsonable(_memo(key, 600, _run, force=force))


# ---------------------------------------------------------------- 双路径（趋势为王·结构修边）
def _trend_block(res: dict) -> dict:
    """按 8.1「趋势为王，结构修边」+ 仿交易师多空通道口径给出趋势状态与"过趋势买"路径。

    通道口径（按 2026-09-08 日报量化标准 + 仓位趋势图实盘事件回归）：
    短线 EMA(H/L,25)、长线 EMA(H/L,90)，滞回状态机；
    四象限仓位：长粉+短红=满仓 / 长粉+短绿=6成 / 长蓝+短红=4成 / 长蓝+短绿=空仓。
    """
    ch = res.get("channel")
    if ch:
        short, long = ch["short"], ch["long"]
        position = ch["position"]
        trend_text = channel_trend_text(ch)
        state = (
            f"长线{long['state']}（上轨 {long['upper']} / 下轨 {long['lower']}）· "
            f"短线{short['state']}（上轨 {short['upper']} / 下轨 {short['lower']}）→ 仓位：{position}；{trend_text}"
        )
        if short["state"] == "红":
            path = f"已具备（短线已过短期趋势，距破位 {short['flip_gap_pct']:.1f}%；仓位 {position}）"
        else:
            path = (f"未触发（需收盘站上短线多线 {short['upper']}，"
                    f"还差 {short['flip_gap']}（{short['flip_gap_pct']:.1f}%）；仓位 {position}）")
        return {
            "state": state, "short": trend_text, "path": path,
            "position": position, "position_pct": ch["position_pct"],
            "short_state": short["state"], "long_state": long["state"],
            "short_upper": short["upper"], "short_lower": short["lower"],
            "long_upper": long["upper"], "long_lower": long["lower"],
            "short_flip_gap": short["flip_gap"], "short_flip_gap_pct": short.get("flip_gap_pct"),
            "short_flip_to": short["flip_to"],
            "long_flip_gap": long["flip_gap"], "long_flip_gap_pct": long.get("flip_gap_pct"),
            "long_flip_to": long["flip_to"],
            "short_since": short.get("since_date"), "long_since": long.get("since_date"),
            "trend_ok": short["state"] == "红",
            "above20": bool(res.get("above20")), "above60": bool(res.get("above60")),
            "bull": bool(res.get("bull")),
        }

    # 兜底：MA 近似（通道数据缺失时）
    ma = res.get("ma") or {}
    ma20, ma60 = ma.get("ma20"), ma.get("ma60")
    above20, above60, bull = res.get("above20"), res.get("above60"), res.get("bull")
    if above20 and above60 and bull:
        state, short = "多头（多头排列 + 价在MA20/MA60之上）", "多头"
    elif above20 and above60:
        state, short = "偏强（价在MA20、MA60之上，均线未完全多头）", "偏强"
    elif above20 or above60:
        state, short = "偏弱（仅站上一条均线）", "偏弱"
    else:
        state, short = "空头（价在MA20、MA60之下）", "空头"
    if above20 and above60 and bull:
        path = "已具备（多头排列 + 站稳两线，趋势路径成立）"
    elif above20:
        path = f"观察（已站上MA20 {ma20}，待站稳MA60 {ma60}）"
    elif above60:
        path = f"观察（价在MA60 {ma60} 之上，尚未收复MA20 {ma20}）"
    else:
        path = f"未触发（需先收复 MA20 {ma20} / MA60 {ma60}）"
    return {
        "state": state, "short": short, "path": path,
        "position": None, "position_pct": None, "trend_ok": bool(above20),
        "above20": bool(above20), "above60": bool(above60), "bull": bool(bull),
        "ma20": ma20, "ma60": ma60,
    }


def _dual_path(res: dict, trend: dict | None = None) -> dict:
    """结构路径 + 趋势路径 的双路径结论（徐老师：有结构按结构买，没结构就过趋势买）。"""
    b = res.get("bottom", {})
    status = b.get("status")
    if status == "100":
        s_path = "✅ 已触发：结构100%（按结构买；纠错看收盘价越线）"
    elif status == "70":
        s_path = "✅ 已触发：结构70%（先买一半，金叉补足）"
    elif status == "dunhua":
        s_path = "⏳ 钝化成立：等 DIF 转折（转折那根K线收盘=70%买点）"
    elif status == "invalid":
        s_path = "❌ 钝化消失：短期不会再有结构（这时看趋势路径）"
    elif status == "idle":
        label = str(b.get("label", ""))
        s_path = label if label.startswith("未触发") else "— 未触发：" + label
    else:
        s_path = "— 无结构"
    trend = trend or _trend_block(res)
    return {
        "structure_path": s_path,
        "trend_path": trend["path"],
        "rule": "有结构按结构买，没结构就过趋势买（趋势为王，结构修边）",
        "active": "结构" if status in ("70", "100") else ("趋势" if trend.get("trend_ok") else "等待"),
        "position": trend.get("position"),
    }


# ---------------------------------------------------------------- 我的持仓
_TOKEN_SPLIT = re.compile(r"[,，、;；\s]+")


def _portfolio_file() -> Path:
    return _cache_dir() / "portfolio.json"


def saved_portfolio() -> dict:
    """读取服务端保存的持仓清单（<cache>/portfolio.json）。"""
    fp = _portfolio_file()
    tokens: list[str] = []
    if fp.exists():
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(data, list):
                tokens = [str(t).strip() for t in data if str(t).strip()]
        except Exception:  # noqa: BLE001
            tokens = []
    return {"tokens": tokens, "count": len(tokens)}


def _normalize_tokens(tokens: list[str]) -> list[str]:
    """名称/代码统一归一化为 6 位代码并去重（无法解析的保留原样，便于前端提示）。"""
    name_map = _name_map(_cache_dir())
    out: list[str] = []
    for t in tokens:
        c = resolve_token(t, name_map)
        out.append(c or str(t).strip())
    return list(dict.fromkeys(out))


def save_portfolio(tokens: list[str] | str, merge: bool = True) -> dict:
    """保存持仓清单（merge=True 与现有清单合并去重；merge=False 直接替换）；token 统一归一化为代码。"""
    new = _normalize_tokens(parse_tokens(tokens))
    old = _normalize_tokens(saved_portfolio()["tokens"])
    out = list(dict.fromkeys([*old, *new])) if merge else new
    fp = _portfolio_file()
    fp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"tokens": out, "count": len(out)}


def parse_tokens(raw: str | list[str]) -> list[str]:
    """把用户输入（名称/代码混排）拆成 token 列表（去重保序）。"""
    if isinstance(raw, str):
        parts = _TOKEN_SPLIT.split(raw)
    else:
        parts = []
        for item in raw:
            parts.extend(_TOKEN_SPLIT.split(str(item)))
    out, seen = [], set()
    for p in parts:
        t = p.strip().replace("　", "")
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def resolve_token(token: str, name_map: dict[str, str]) -> str | None:
    """单个 token -> 6 位代码。支持：600519 / 600519.SH / 中文名（精确→前缀→包含，唯一才用）。"""
    t = str(token).strip().replace(" ", "")
    m = re.match(r"^(\d{6})(?:\.(?:SH|SZ|BJ))?$", t.upper())
    if m:
        return m.group(1)
    if t in name_map:
        return name_map[t]
    hits = {c for n, c in name_map.items() if n.startswith(t) or t in n}
    if len(hits) == 1:
        return hits.pop()
    return None


def _name_map(cache_dir: Path) -> dict[str, str]:
    lst = fetch_stock_list(cache_dir)
    out: dict[str, str] = {}
    for code, name in zip(lst["code"].astype(str), lst["name"].astype(str)):
        n = name.strip()
        if n and n not in out:
            out[n] = code.zfill(6)
    return out


def portfolio_analysis(tokens: list[str] | str, force: bool = False, asof: str | None = None,
                       fwd_days: int = 0, simulate: bool = False) -> dict:
    """持仓跟踪：多只股票（名称/代码混排）→ 逐只徐氏指标汇总。

    asof: 回测截止日；fwd_days: 截止日后 N 日表现（回测列）；simulate: 按规则模拟（规则模拟列）。
    """
    cache = _cache_dir()
    token_list = parse_tokens(tokens)
    token_key = hashlib.md5("|".join(token_list).encode("utf-8")).hexdigest()[:12]
    key = (f"portfolio:{token_key}:{_norm_asof(asof) or 'latest'}:"
           f"{max(0, min(int(fwd_days or 0), 60))}:{int(bool(simulate))}")

    def _run():
        return _portfolio_run(token_list, cache, force=force, asof=asof, fwd_days=fwd_days,
                              simulate=simulate)

    return jsonable(_memo(key, 600, _run, force=force))


def _portfolio_run(token_list: list[str], cache: Path, force: bool = False,
                   asof: str | None = None, fwd_days: int = 0, simulate: bool = False) -> dict:
    name_map = _name_map(cache)
    sw = load_sw_cache(cache)  # 申万一级行业映射（「行业」列）

    items, unresolved, seen_codes = [], [], set()
    for token in token_list:
        code = resolve_token(token, name_map)
        if not code:
            unresolved.append(token)
            continue
        if code in seen_codes:
            continue
        seen_codes.add(code)
        try:
            res = stock_analysis(code, force=force, asof=asof, fwd_days=fwd_days, simulate=simulate)
        except Exception as e:  # noqa: BLE001
            unresolved.append(f"{token}（分析失败：{e}）")
            continue
        b, t = res["bottom"], res["top"]
        fail_line = b.get("fail_line")
        correction = b.get("correction_line")
        trend = res.get("trend") or _trend_block(res)
        paths = res.get("paths") or _dual_path(res, trend)
        fwd = res.get("fwd")
        fwd_text, fwd_detail = fwd_display(fwd) if fwd is not None else (None, None)
        sim = res.get("sim")
        sim_text, sim_detail = sim_display(sim) if sim is not None else (None, None)
        items.append({
            "token": token,
            "code": code,
            "name": res.get("name") or token,
            "industry": sw.get(code),
            "asof": res["asof"],
            "close": res["close"],
            "pct": res["pct"],
            "verdict": res["verdict"],
            "advice": res.get("advice"),
            "bottom_status": b["status"],
            "bottom_label": b["label"],
            "top_status": t["status"],
            "top_label": t["label"],
            "dif": res["dif"],
            "bar": res["bar"],
            "bar_color": res["bar_color"],
            "fail_line": None if fail_line is None else round(float(fail_line), 3),
            "correction_line": None if correction is None else round(float(correction), 2),
            "level": b.get("level"),
            "td_bottom": res["td_bottom"],
            "td_top": res["td_top"],
            "td_text": res.get("td_text"),
            "vol_ratio": res["vol_ratio_5_20"],
            "bull": res["bull"],
            "trend_state": trend["state"],
            "trend_short": trend["short"],
            "trend_path": trend["path"],
            "position": trend.get("position"),
            "position_pct": trend.get("position_pct"),
            "short_state": trend.get("short_state"),
            "long_state": trend.get("long_state"),
            "structure_path": paths["structure_path"],
            "active_path": paths["active"],
            "fwd_text": fwd_text,
            "fwd_detail": fwd_detail,
            "sim_text": sim_text,
            "sim_detail": sim_detail,
            "ref": b.get("ref"),
            "floor": b.get("floor"),
        })
    return {"items": items, "unresolved": unresolved, "count": len(items)}
