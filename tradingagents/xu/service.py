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
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from tradingagents import limit_up as limit_up_stats

from .datasource import (
    batch_klines,
    cached_kline,
    close_cutoff,
    completed_days,
    cut_asof,
    estimate_kline_count,
    fetch_kline,
    fetch_quotes,
    fetch_stock_list,
    to_tencent_symbol,
)
from .scan import build_universe, fwd_display, scan_universe, sector_summary, sim_display, simulate_rules
from .sector_index import OVERVIEW_RETURN_PERIODS, period_return, quick_group_curves, quick_sector_curves, sector_curve
from . import em_industry, fundamentals, indicator_summary, periods, plan, volume_pool, volume_streak
from .sectors import SW_L1_LIST, load_sw_cache, sw_cache_meta
from .market import compare_report, latest_report as read_latest_report
from .replay import replay
from .xu_rules import analyze, display_status, dunhua_nine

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
    for cand in (repo.parent / "变现" / "徐老师" / "日报", repo.parent / "徐老师" / "日报",
                 repo.parent / "股票投资" / "徐老师" / "日报"):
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
                {"code": "sh000300", "name": "沪深300"},
                {"code": "sh000016", "name": "上证50"},
                {"code": "sh000905", "name": "中证500"},
                {"code": "sh000852", "name": "中证1000"},
                {"code": "sh000688", "name": "科创50"},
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


INSPECTION_HOLDINGS_NAME = "inspection_holdings.json"
_INSPECTION_HOLDINGS_LOCK = threading.Lock()


def _inspection_holdings_codes() -> list[str]:
    fp = _cache_dir() / INSPECTION_HOLDINGS_NAME
    if not fp.exists():
        return []
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
        tokens = data.get("tokens") if isinstance(data, dict) else data
        if not isinstance(tokens, list):
            return []
    except Exception:  # noqa: BLE001
        return []
    codes: list[str] = []
    for raw in tokens:
        match = CODE_RE.match(str(raw).strip())
        code = match.group(1) if match else str(raw).strip()
        if re.fullmatch(r"\d{6}", code) and code not in codes:
            codes.append(code)
    return codes


def _inspection_holdings_items(codes: list[str]) -> dict:
    try:
        _, code_name = _name_maps(_cache_dir())
    except Exception:  # noqa: BLE001
        code_name = {}
    industries = _favorite_industries()
    items = []
    for code in codes:
        item = {"code": code, "name": code_name.get(code) or code}
        industry = industries.get(code)
        if industry:
            item["industry"] = industry
        items.append(item)
    return {"items": items, "count": len(items)}


def _save_inspection_codes(codes: list[str]) -> None:
    cache = _cache_dir()
    cache.mkdir(parents=True, exist_ok=True)
    fp = cache / INSPECTION_HOLDINGS_NAME
    tmp = fp.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"tokens": codes}, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(fp)


def inspection_holdings() -> dict:
    """个股检查右侧的独立持仓列表（不读取、不同步 portfolio.json）。"""
    return _inspection_holdings_items(_inspection_holdings_codes())


def add_inspection_holdings(items: list[dict]) -> dict:
    with _INSPECTION_HOLDINGS_LOCK:
        codes = _inspection_holdings_codes()
        for item in items:
            match = CODE_RE.match(str((item or {}).get("code", "")).strip())
            code = match.group(1) if match else str((item or {}).get("code", "")).strip()
            if not re.fullmatch(r"\d{6}", code):
                raise ValueError("股票代码必须为六位数字")
            if code not in codes:
                codes.append(code)
        _save_inspection_codes(codes)
        return _inspection_holdings_items(codes)


def delete_inspection_holding(code: str) -> dict:
    code = str(code).strip()
    if not re.fullmatch(r"\d{6}", code):
        raise ValueError("股票代码必须为六位数字")
    with _INSPECTION_HOLDINGS_LOCK:
        codes = [item for item in _inspection_holdings_codes() if item != code]
        _save_inspection_codes(codes)
        return _inspection_holdings_items(codes)


def clear_inspection_holdings() -> dict:
    with _INSPECTION_HOLDINGS_LOCK:
        _save_inspection_codes([])
        return {"items": [], "count": 0}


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


def _favorites_connection() -> sqlite3.Connection:
    cache = _cache_dir()
    cache.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(cache / "stock_favorites.sqlite3", timeout=10)
    conn.execute("CREATE TABLE IF NOT EXISTS favorites (code TEXT PRIMARY KEY, name TEXT NOT NULL)")
    return conn


def _favorite_industries() -> dict[str, str]:
    """用东财二级行业映射补充收藏分类；快照缺失时由前端归入未分类。"""
    try:
        snap = em_industry.load_snapshot(_cache_dir(), build_if_missing=False)
        mapping = snap.get("all_industry") or {}
        return {
            str(code): str((meta or {}).get("industry") or "").strip()
            for code, meta in mapping.items()
            if isinstance(meta, dict) and str((meta or {}).get("industry") or "").strip()
        }
    except Exception:  # noqa: BLE001
        return {}


def _favorite_rows(conn: sqlite3.Connection) -> dict:
    rows = conn.execute("SELECT code, name FROM favorites ORDER BY rowid").fetchall()
    industries = _favorite_industries()
    items = []
    for code, name in rows:
        item = {"code": code, "name": name}
        industry = industries.get(code)
        if industry:
            item["industry"] = industry
        items.append(item)
    return {"items": items}


def stock_favorites() -> dict:
    with closing(_favorites_connection()) as conn:
        return _favorite_rows(conn)


def stock_favorite_indicators(force: bool = False) -> dict:
    """收藏清单、收盘指标摘要和独立的盘中报价（只读）。"""
    with closing(_favorites_connection()) as conn:
        favorites = _favorite_rows(conn)["items"]
    symbols = {item["code"]: to_tencent_symbol(item["code"]) for item in favorites}
    codes_key = ",".join(symbols)
    key = f"favorite_indicators:{close_cutoff().date()}:{codes_key}"

    def _now():
        return datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S")

    def _build_indicators():
        cfg = get_config()
        cache = _cache_dir()

        def _one(code: str, name: str):
            try:
                payload = _stock_payload(cfg, cache, code, name=name, min_bars=60)
            except Exception:  # noqa: BLE001
                payload = None
            ind = indicator_summary.summarize(payload)
            if not ind:
                return code, None
            return code, {
                "asof": ind.get("asof"), "bottom_status": ind.get("bottom_status"),
                "position": ind.get("position"), "td_text": ind.get("td_text"),
            }

        items: dict[str, dict] = {}
        if favorites:
            with ThreadPoolExecutor(max_workers=8) as ex:
                futs = [ex.submit(_one, item["code"], item["name"]) for item in favorites]
                for fu in as_completed(futs):
                    try:
                        code, value = fu.result()
                    except Exception:  # noqa: BLE001
                        continue
                    if value is not None:
                        items[code] = value
        return {"items": items, "updated": _now()}

    def _build_quotes():
        quotes: dict[str, dict] = {}
        try:
            raw_quotes = fetch_quotes(list(symbols.values()), retries=1, timeout=4) if symbols else {}
        except Exception:  # noqa: BLE001
            raw_quotes = {}
        for code, symbol in symbols.items():
            q = raw_quotes.get(symbol, {})
            price, pct, stamp = q.get("price"), q.get("pct"), q.get("time")
            if (not isinstance(price, (int, float)) or not np.isfinite(price) or price <= 0
                    or not isinstance(pct, (int, float)) or not np.isfinite(pct)):
                continue
            if not isinstance(stamp, str) or not re.fullmatch(r"[0-9]{14}", stamp):
                continue
            try:
                quote_time = datetime.strptime(stamp, "%Y%m%d%H%M%S").isoformat(sep=" ")
            except ValueError:
                continue
            quotes[code] = {"price": price, "pct": pct, "time": quote_time}
        return {"quotes": quotes, "updated": _now()}

    indicators = _memo(key, _build_indicators, ttl=60.0, force=force)
    live = _memo(f"favorite_quotes:{codes_key}", _build_quotes, ttl=10.0, force=force)
    return {"favorites": favorites, "count": len(favorites), "items": indicators["items"],
            "quotes": live["quotes"], "quote_source": "腾讯行情",
            "updated": max(indicators["updated"], live["updated"])}


def add_stock_favorites(items: list[dict]) -> dict:
    normalized = []
    for item in items:
        code = item["code"].strip()
        name = item["name"].strip()
        if not re.fullmatch(r"\d{6}", code) or not name:
            raise ValueError("收藏需要六位股票代码和名称")
        normalized.append((code, name))
    with closing(_favorites_connection()) as conn, conn:
        conn.executemany("INSERT OR IGNORE INTO favorites (code, name) VALUES (?, ?)", normalized)
        return _favorite_rows(conn)


def delete_stock_favorite(code: str) -> dict:
    if not re.fullmatch(r"\d{6}", code):
        raise ValueError("股票代码必须为六位数字")
    with closing(_favorites_connection()) as conn, conn:
        conn.execute("DELETE FROM favorites WHERE code = ?", (code,))
        return _favorite_rows(conn)


STOCK_NOTES_NAME = "stock_notes.json"
_STOCK_NOTES_LOCK = threading.Lock()


def stock_notes() -> dict:
    """读取个股记录（<cache>/stock_notes.json）。"""
    fp = _cache_dir() / STOCK_NOTES_NAME
    if not fp.exists():
        return {"notes": {}}
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"notes": {}}
    raw = data.get("notes") if isinstance(data, dict) else {}
    notes = {}
    if isinstance(raw, dict):
        for code, entry in raw.items():
            text = str(entry.get("text") or "") if isinstance(entry, dict) else str(entry or "")
            if text.strip():
                notes[str(code)] = text
    return {"notes": notes}


def save_stock_note(code: str, text: str) -> dict:
    """保存个股记录（空内容删除），写入 <cache>/stock_notes.json。"""
    code = str(code).strip()
    if not re.fullmatch(r"\d{6}", code):
        raise ValueError("股票代码必须为六位数字")
    text = str(text or "")
    if len(text) > 5000:
        raise ValueError("个股记录不能超过 5000 字")
    cache = _cache_dir()
    fp = cache / STOCK_NOTES_NAME
    with _STOCK_NOTES_LOCK:
        data = {}
        if fp.exists():
            try:
                loaded = json.loads(fp.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("notes"), dict):
                    data = loaded
            except Exception:  # noqa: BLE001
                data = {}
        notes = data.get("notes") if isinstance(data.get("notes"), dict) else {}
        updated = time.strftime("%Y-%m-%d %H:%M:%S")
        if text.strip():
            notes[code] = {"text": text, "updated": updated}
        else:
            notes.pop(code, None)
        data = {"notes": notes, "updated": updated}
        cache.mkdir(parents=True, exist_ok=True)
        tmp = fp.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(fp)
    return {"code": code, "text": text if text.strip() else "", "updated": updated}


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
def latest_report(report_dir: Path | None = None) -> dict:
    return read_latest_report(report_dir or _report_dir())


def _index_payload(cfg: dict, cache: Path, item: dict, force: bool = False) -> dict:
    count = cfg["data"]["kline_count"]
    hours = cfg["data"]["kline_cache_hours"]
    df = cached_kline(item["code"], "day", count, cache / "kline", cache_hours=hours, force=force)
    df = completed_days(df).tail(count)
    if len(df) < 120:
        raise ValueError("指数完整日线不足120根")
    res = analyze(df, item["name"])
    ch = res["channel"]
    return {
        "code": item["code"], "name": item["name"], "asof": res["asof"], "close": res["close"],
        "pct": res["pct"], "dif": res["dif"], "dea": res["dea"], "bar": res["bar"],
        "bottom_status": display_status(res["bottom"]), "bottom_label": res["bottom"]["label"],
        "top_status": display_status(res["top"]), "level": res["bottom"].get("level"),
        "fail_line": res["bottom"].get("fail_line"), "correction_line": res["bottom"].get("correction_line"),
        "td_text": res["td_text"], "trend_text": res["trend_short"], "trend_state": res["trend_state"],
        "channel": ch, "position": ch["position"],
        "advice": res["advice"], "verdict": res["verdict"],
    }


def market_snapshot(force: bool = False) -> dict:
    """大盘：主要指数结构状态 + 徐老师日报仓位 + 多空通道（仿交易师口径）。"""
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
        report["comparisons"] = compare_report(report, indices)
        report["history"] = replay(cache, _report_dir(), cfg["market"]["indices"])
        asof = indices[0].get("asof")
        peers = [r for r in indices[:6] if asof and r.get("asof") == asof]
        coordination = {"asof": asof, "available": len(peers)}
        for side, nine in (("bottom", "底9"), ("top", "顶9")):
            coordination[side] = [r["name"] for r in peers if r[side + "_status"] in ("70", "100")]
            coordination[side + "_nine"] = [r["name"] for r in peers
                                            if r[side + "_status"] == "dunhua" and r["td_text"] == nine]
        return {
            "indices": indices,
            "coordination": coordination,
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


def strategy_plan(positions: list[dict], *, days: int, sector_count: int, per_sector: int,
                  cash_only: bool, stock_cap: float, sector_cap: float, ceiling: float,
                  report_pct: float | None = None) -> dict:
    """按最近收盘日联动上证、东财二级行业和个股。只读持仓，不写入清单。"""
    if cash_only and positions:
        raise ValueError("空仓推演不能同时填报持仓")
    if len({p["code"] for p in positions}) != len(positions):
        raise ValueError("同一股票请合并填报成本和仓位")
    if round(sum(p["weight"] for p in positions), 6) > 100:
        raise ValueError("总仓位不能超过 100%")
    cache = _cache_dir()
    data = get_config()["data"]
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    cutoff = now.replace(hour=15, minute=5, second=0, microsecond=0)
    if now < cutoff:
        cutoff -= timedelta(days=1)
    # 不把收盘前写入的当日缓存当作最终日线。
    hours = min(data["kline_cache_hours"], (now - cutoff).total_seconds() / 3600)
    count = min(640, max(320, data["kline_count"]))
    index = cached_kline("sh000001", "day", count, cache / "kline", cache_hours=hours, min_rows=121)
    index = completed_days(index, now).tail(count)
    if index is None or len(index) < max(120, days + 1):
        raise RuntimeError("上证指数完整日线不足")
    dates = index["date"].dt.strftime("%Y-%m-%d").tolist()
    if any(p.get("entry") and p["entry"] > dates[-1] for p in positions):
        raise ValueError(f"入场日不能晚于分析日 {dates[-1]}")
    market = analyze(index, "上证指数", "000001")
    strong = market["channel"]["short"]["state"] == "红"
    snap = em_industry.load_snapshot(cache, build_if_missing=False)
    warning = None
    try:
        curves = json.loads((cache / ROTATION_CACHE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        curves = {}
    sectors = plan.rank_sectors(curves.get("series", {}), dates[-days - 1:], strong, sector_count)
    if not sectors or not snap.get("universe"):
        warning = "无可用同向行业或板块快照，暂不分配新增仓位"
    elif snap.get("date") != dates[-1] or curves.get("date") != dates[-1]:
        warning = "板块快照与指数收盘不同日，暂停新增"
    if (cutoff.date() - index["date"].iat[-1].date()).days > 3:
        warning = "指数行情已超过三天，暂停新增"

    universe = {}
    groups = em_industry.industry_groups(snap, top_n=per_sector)
    for sector in sectors:
        frame = groups.get(sector["industry"])
        sector["count"] = 0 if frame is None else len(frame)
        if frame is not None:
            for row in frame.to_dict("records"):
                universe[row["code"]] = {**row, "industry": sector["industry"], "selected": True}
    metadata = snap.get("all_industry") or {}
    for p in positions:
        code = p["code"]
        info = metadata.get(code, {})
        universe.setdefault(code, {"name": info.get("name") or code, "industry": info.get("industry") or "",
                                   "selected": False})
    symbols = {code: to_tencent_symbol(code) for code in universe}
    klines = batch_klines(list(symbols.values()), cache / "kline", "day", count, hours,
                          data["fetch_workers"], min_rows=max(120, days + 1), qfq=True)
    frames = {code: cut_asof(klines[sym], dates[-1]).tail(count) for code, sym in symbols.items()
              if klines.get(sym) is not None}
    return plan.build_plan(index, market, sectors, universe, frames, positions, days=days,
                           cash_only=cash_only, stock_cap=stock_cap, sector_cap=sector_cap,
                           ceiling=ceiling, report_pct=report_pct, warning=warning)


def _scan_status(struct: dict) -> str:
    """扫描表只展示有效信号，个股详情保留原始阶段与纠错标记。"""
    return display_status(struct)


def _scan_events(r: dict) -> dict:
    b = r["bottom"]
    return {"bottom_event": b.get("event"), "bottom_turn": b.get("turn_date"),
            "bottom_nine": dunhua_nine(b, r["td_bottom"]), "trend_event": r["trend_event"]}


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
                **_scan_events(r),
                "code": r["code"], "name": r["name"], "close": r["close"], "pct": r["pct"],
                "asof": r["asof"], "mktcap": r.get("mktcap"),
                "bottom_status": _scan_status(b), "bottom_label": b["label"], "top_status": _scan_status(t),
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
        latest = max((r["asof"] for r in rows), default=None)
        stale = [r["code"] for r in rows if r["asof"] != latest]
        rows = [r for r in rows if r["asof"] == latest]
        counts = {}
        for row in rows:
            counts[row["bottom_status"]] = counts.get(row["bottom_status"], 0) + 1
        first_tier = [r for r in rows if r["bottom_status"] in ("100", "70")]
        second_tier = [r for r in rows if r["bottom_status"] == "dunhua"]
        return {
            "industry": industry, "top_n": top_n, "asof": latest, "requested_asof": asof,
            "stale": stale, "fwd_days": fwd_days,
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
            "bottom_status": display_status(res["bottom"]), "bottom_label": res["bottom"]["label"],
            "top_status": display_status(res["top"]), "position": res["channel"]["position"],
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


def em_industry_catalog(top_n: int = em_industry.DEFAULT_TOP_N) -> dict:
    """东财二级行业列表（沪深主板可交易股票口径）。"""
    snap = em_industry.load_snapshot(_cache_dir())
    return em_industry.catalog(snap, top_n=top_n)


def em_industry_stocks(industry: str, top_n: int = em_industry.DEFAULT_TOP_N) -> dict:
    """某东财二级行业：沪深主板股票中的市值与成交量前 top_n。

    榜单覆盖行业全部沪深主板股票（不仅限持仓），并标记是否在用户持仓中；
    行业主板数量不足 top_n 时如实返回全部，由前端提示原因。
    """
    snap = em_industry.load_snapshot(_cache_dir())
    res = em_industry.industry_stocks(snap, industry, top_n=top_n)
    universe = {u["code"]: u for u in (snap.get("universe") or [])}
    all_ind = snap.get("all_industry") or {}
    portfolio_codes = set(saved_portfolio()["tokens"])

    # 行业全部沪深主板股票（快照已排除 ST/停牌/科创/创业/北交所）。
    candidates: dict[str, dict] = {}
    for code, u in universe.items():
        meta = all_ind.get(code) or {}
        if (u.get("industry") or meta.get("industry")) != industry:
            continue
        market = u.get("market") or meta.get("market") or ""
        if not em_industry.is_main_board_stock(code, market):
            continue
        candidates[code] = {
            "code": code,
            "name": u.get("name") or meta.get("name") or code,
            "market": market,
            "in_screen": False,
            "held": code in portfolio_codes,
            "mktcap": u.get("mktcap"), "volume": u.get("volume"),
            "amount_wan": u.get("amount_wan"), "turnover": u.get("turnover"),
            "price": u.get("price"), "pct": u.get("pct"),
        }

    # 持仓里可能存在快照未覆盖的主板风险警示/停牌股票，也纳入候选。
    for code in portfolio_codes:
        meta = all_ind.get(code) or {}
        if meta.get("industry") != industry or not em_industry.is_main_board_stock(code, meta.get("market")):
            continue
        if code in candidates:
            continue
        u = universe.get(code)
        candidates[code] = {
            "code": code,
            "name": (u or meta).get("name") or code,
            "market": meta.get("market") or "",
            "in_screen": False,
            "held": True,
        }
        if u:
            candidates[code].update({
                "mktcap": u.get("mktcap"), "volume": u.get("volume"),
                "amount_wan": u.get("amount_wan"), "turnover": u.get("turnover"),
                "price": u.get("price"), "pct": u.get("pct"),
            })

    missing = [c["code"] for c in candidates.values() if "mktcap" not in c]
    if missing:
        try:
            qmap = em_industry.fetch_quotes_full(missing)
        except Exception:  # noqa: BLE001
            qmap = {}
        for c in candidates.values():
            q = qmap.get(c["code"])
            if q and "mktcap" not in c:
                c.update({
                    "mktcap": round(float(q.get("mktcap") or 0), 2),
                    "volume": float(q.get("volume") or 0),
                    "amount_wan": round(float(q.get("amount_wan") or 0), 2),
                    "turnover": float(q.get("turnover") or 0),
                    "price": float(q.get("price") or 0),
                    "pct": float(q.get("pct") or 0),
                })

    candidate_list = list(candidates.values())
    ranked_cap = sorted(candidate_list, key=lambda h: (-(h.get("mktcap") or 0), h["code"]))
    for i, h in enumerate(ranked_cap, 1):
        h["rank_cap"] = i
    ranked_vol = sorted(candidate_list, key=lambda h: (-(h.get("volume") or 0), h["code"]))
    for i, h in enumerate(ranked_vol, 1):
        h["rank_vol"] = i

    held_items = [h for h in ranked_cap if h.get("held")]
    held_codes = {h["code"] for h in held_items}
    screen_codes = {s["code"] for s in res.get("stocks") or []}
    for s in res.get("stocks") or []:
        s["held"] = s["code"] in held_codes
    for h in candidate_list:
        h["in_screen"] = h["code"] in screen_codes

    res["holdings"] = held_items
    res["holdings_count"] = len(held_items)
    res["main_board_count"] = len(candidate_list)
    cap_list = ranked_cap[:top_n]
    vol_list = ranked_vol[:top_n]
    # 涨停池与东财二级行业名称不一定相同，通过代码与已筛选持仓关联。
    try:
        limit_snapshot = limit_up_stats.get_day()
    except Exception:  # noqa: BLE001
        limit_snapshot = None
    limit_items = []
    if isinstance(limit_snapshot, dict) and isinstance(limit_snapshot.get("zt_pool"), list):
        held_by_code = {h["code"]: h for h in held_items}
        seen = set()
        for stock in limit_snapshot["zt_pool"]:
            code = stock.get("code") if isinstance(stock, dict) else None
            if code not in held_by_code or code in seen:
                continue
            seen.add(code)
            limit_items.append({
                **held_by_code[code],
                "limit_up": {key: stock.get(key) for key in
                             ("price", "pct", "limit_days", "first_seal", "last_seal", "seal_fund", "break_times")},
            })
        res["limit_up"] = {"date": limit_snapshot.get("date"), "updated": limit_snapshot.get("updated"),
                           "items": limit_items}
    else:
        res["limit_up"] = {"items": [], "error": "暂无或无法读取涨停统计缓存（交易日08:00–20:00每10分钟更新）"}
    streak = volume_streak.industry_volume_streak(held_items, _cache_dir(), snap)
    res["volume_streak"] = streak
    streak_items = streak["items"]
    # 为展示的个股补充徐氏结构指标（与「我的持仓」指标汇总同口径）
    cfg = get_config()
    cache = _cache_dir()
    need = {}
    for h in cap_list + vol_list + limit_items + streak_items:
        need.setdefault(h["code"], h.get("name") or h["code"])

    def _ind(code: str, name: str):
        try:
            payload = _stock_payload(cfg, cache, code, name=name, min_bars=60)
        except Exception:  # noqa: BLE001
            payload = None
        return code, indicator_summary.summarize(payload)

    ind_map: dict = {}
    if need:
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = [ex.submit(_ind, c, n) for c, n in need.items()]
            for fu in as_completed(futs):
                try:
                    c, v = fu.result()
                    ind_map[c] = v
                except Exception:  # noqa: BLE001
                    continue
    for h in cap_list + vol_list + limit_items + streak_items:
        h["indicator"] = ind_map.get(h["code"])

    res["leaders"] = {
        "cap": ranked_cap[0] if ranked_cap else None,
        "volume": ranked_vol[0] if ranked_vol else None,
        "cap_list": cap_list,
        "volume_list": vol_list,
    }
    return res

def volume_pool_catalog() -> dict:
    """自选股池（前一交易日成交量前20/行业）概览。"""
    return volume_pool.pool_catalog(_cache_dir())


def volume_pool_industry(industry: str) -> dict:
    """某行业的自选股池（前一交易日成交量前20，沪深主板可交易股票，不按持仓过滤）。"""
    res = volume_pool.pool_industry_stocks(industry, _cache_dir())
    stocks = res.get("stocks") or []
    if stocks:
        res["stocks"] = [s for s in stocks if em_industry.is_main_board_stock(s["code"], s.get("market"))]
        res["count"] = len(res["stocks"])
    return res


def volume_pool_refresh(use_llm: bool = True) -> dict:
    """手动触发自选股池维护。"""
    pool = volume_pool.run_daily_job(_cache_dir(), use_llm=use_llm)
    return {
        "date": pool.get("date"), "updated": pool.get("updated"),
        "count": pool.get("count"), "stock_count": pool.get("stock_count"),
        "llm": pool.get("llm"), "status": pool.get("last_attempt_status"),
    }


PAGE_CACHE_TTL = 10 * 60 + 120  # 10 分钟定时刷新 + 2 分钟容错
OVERVIEW_CACHE = "em_sectors_overview.json"
ROTATION_CACHE = "sector_rotation_curves.json"
REFRESH_STATUS = "page_refresh_status.json"


def _build_overview_and_rotation(cfg: dict, cache: Path, top_n: int,
                                 force_klines: bool = False) -> tuple[dict, dict]:
    """一次合成计算同时产出「板块概览」与「板块轮动曲线」两份磁盘缓存。"""
    snap = em_industry.load_snapshot(cache)
    groups = em_industry.industry_groups(snap, top_n=top_n)
    data = quick_group_curves(cfg, cache, groups, bars=260, force_klines=force_klines)
    ranked = em_industry.ranked_industries(snap.get("universe") or [], top_n=em_industry.DEFAULT_TOP_N)
    cap_df = pd.DataFrame(snap.get("universe") or [])
    if not cap_df.empty:
        cap_df["mktcap"] = cap_df["mktcap"].astype(float)
        cap_by_ind = cap_df.groupby("industry")["mktcap"].sum().to_dict()
    else:
        cap_by_ind = {}
    rows = []
    series = {}
    for ind in sorted(groups.keys()):
        it = data.get(ind)
        selected = len((ranked.get(ind) or {}).get("stocks") or [])
        total_cap = round(float(cap_by_ind.get(ind, 0) or 0), 2)
        if not it:
            rows.append({"industry": ind, "error": "有效成分股不足（<5）",
                         "members": len(groups[ind]), "selected": selected,
                         "mktcap": total_cap})
            continue
        rows.append({
            "industry": ind, "close": float(it["close"]) if it.get("close") is not None else None,
            "pct5": float(it["pct5"]) if it.get("pct5") is not None else None,
            "pct20": float(it["pct20"]) if it.get("pct20") is not None else None,
            **{f"pct{days}": it.get(f"pct{days}") for days in OVERVIEW_RETURN_PERIODS},
            "breadth": float(it["breadth"]) if it.get("breadth") is not None else None,
            "members": it.get("members"),
            "selected": selected, "mktcap": total_cap,
            "bottom_status": it.get("bottom_status"), "bottom_label": it.get("bottom_label"),
            "top_status": it.get("top_status"), "position": it.get("position"),
            "trend_text": it.get("trend_text"), "td_text": it.get("td_text"),
            "advice": it.get("advice"), "verdict": it.get("verdict"), "asof": it.get("asof"),
        })
        idx = it.get("index")
        if idx is not None and len(idx):
            series[ind] = {
                "dates": [str(d)[:10] for d in idx["date"]],
                "close": [float(c) for c in idx["close"]],
            }
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    overview = {"rules_version": 2, "count": len(rows), "rows": rows, "top_n": top_n,
                "date": snap.get("date"), "updated": now}
    rotation = {"date": snap.get("date"), "updated": now, "series": series}
    cache.mkdir(parents=True, exist_ok=True)
    try:
        (cache / OVERVIEW_CACHE).write_text(json.dumps(overview, ensure_ascii=False), encoding="utf-8")
        (cache / ROTATION_CACHE).write_text(json.dumps(rotation, ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    return overview, rotation


def _disk_fresh(fp: Path, ttl: float = PAGE_CACHE_TTL) -> bool:
    try:
        return fp.exists() and (time.time() - fp.stat().st_mtime) <= ttl
    except Exception:  # noqa: BLE001
        return False


def em_sectors_overview(top_n: int | None = None, force: bool = False) -> dict:
    """板块概览（东财二级行业）：优先读 10 分钟定时刷新生成的磁盘缓存。"""
    cfg = get_config()
    cache = _cache_dir()
    top_n = top_n or cfg["scan"]["quick_top_n"]
    fp = cache / OVERVIEW_CACHE
    if not force and _disk_fresh(fp):
        try:
            d = json.loads(fp.read_text(encoding="utf-8"))
            if d.get("rules_version") != 2 and any("bottom_status" in row for row in d.get("rows", [])):
                raise ValueError("旧版结构缓存需要重算")
            if d.get("rows") and d.get("top_n") == top_n:
                missing = [row for row in d["rows"] if not row.get("error") and
                           any(f"pct{days}" not in row for days in OVERVIEW_RETURN_PERIODS)]
                if not missing:
                    return d
                rotation = json.loads((cache / ROTATION_CACHE).read_text(encoding="utf-8"))
                series = rotation.get("series") or {}
                if (d.get("updated") and rotation.get("updated") == d.get("updated") and rotation.get("date") == d.get("date")
                        and all(row.get("industry") in series for row in missing)):
                    for row in missing:
                        closes = series[row["industry"]].get("close") or []
                        row.update({f"pct{days}": period_return(closes, days) for days in OVERVIEW_RETURN_PERIODS})
                    return d
        except Exception:  # noqa: BLE001
            pass
    overview, _ = _build_overview_and_rotation(cfg, cache, top_n)
    return overview



def em_sectors_live(top_n: int | None = None, force: bool = False) -> dict:
    """东财二级行业实时涨幅：成分股（每行业市值前 top_n）实时涨跌幅等权平均。"""
    cfg = get_config()
    top_n = top_n or cfg["scan"]["quick_top_n"]

    def _build():
        cache = _cache_dir()
        snap = em_industry.load_snapshot(cache, build_if_missing=False)
        groups = em_industry.industry_groups(snap, top_n=top_n)
        if not groups:
            return {"date": snap.get("date"), "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "rows": [], "source": "无快照", "error": "暂无行业快照，无法计算实时涨幅"}
        universe = {u["code"]: u for u in (snap.get("universe") or [])}
        codes = sorted({code for group in groups.values() for code in group["code"]})
        quotes = {}
        source = "腾讯实时行情"
        try:
            quotes = fetch_quotes([to_tencent_symbol(code) for code in codes])
        except Exception:  # noqa: BLE001
            source = "行情快照兜底"
        rows = []
        for industry, group in sorted(groups.items()):
            pcts = []
            for code in group["code"]:
                quote = quotes.get(to_tencent_symbol(code))
                value = quote.get("pct") if isinstance(quote, dict) else None
                if value is None:
                    value = (universe.get(code) or {}).get("pct")
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    continue
                if np.isfinite(value):
                    pcts.append(value)
            rows.append({
                "industry": industry,
                "pct": round(float(sum(pcts) / len(pcts)), 2) if pcts else None,
                "count": len(pcts),
            })
        return {"date": snap.get("date"), "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                "rows": rows, "source": source}

    return _memo(f"em_sectors_live:{top_n}", _build, ttl=30.0, force=force)

def _rotation_curves(cache: Path, force: bool = False) -> dict:
    """东财二级行业等权指数收盘序列（磁盘缓存，由 10 分钟定时任务刷新）。"""
    fp = cache / ROTATION_CACHE
    if not force and _disk_fresh(fp):
        try:
            d = json.loads(fp.read_text(encoding="utf-8"))
            if d.get("series"):
                return d
        except Exception:  # noqa: BLE001
            pass
    cfg = get_config()
    _, rotation = _build_overview_and_rotation(cfg, cache, cfg["scan"]["quick_top_n"])
    return rotation


def refresh_page_caches(force_klines: bool = False) -> dict:
    """刷新页面数据缓存：东财二级快照 + 日K最后一根 + 板块概览/轮动 + 大盘快照。

    由后端内置调度在 08:00–20:00 每 10 分钟执行一次；结果写入 data_cache_xu/ 下的缓存文件。
    """
    cfg = get_config()
    cache = _cache_dir()
    t0 = time.time()
    status: dict = {"started": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        snap = em_industry.build_snapshot(cache)
        status["snapshot"] = {"date": snap.get("date"), "count": snap.get("count")}
        status["klines"] = em_industry.sync_klines_from_snapshot(cache, snap)
        overview, rotation = _build_overview_and_rotation(
            cfg, cache, cfg["scan"]["quick_top_n"], force_klines=force_klines)
        status["overview"] = {"count": overview.get("count"), "date": overview.get("date")}
        status["rotation"] = {"count": len(rotation.get("series") or {}), "date": rotation.get("date")}
        for item in cfg["market"]["indices"]:
            try:
                cached_kline(item["code"], "day", cfg["data"]["kline_count"], cache / "kline",
                             cache_hours=0, force=True)
            except Exception:  # noqa: BLE001
                pass
        try:
            market_snapshot(force=True)
        except Exception as e:  # noqa: BLE001
            status["market_error"] = str(e)[:200]
        status["status"] = "ok"
    except Exception as e:  # noqa: BLE001
        status["status"] = f"error: {str(e)[:300]}"
        raise
    finally:
        status["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        status["elapsed"] = round(time.time() - t0, 1)
        try:
            (cache / REFRESH_STATUS).write_text(
                json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    return status


def refresh_status() -> dict:
    fp = _cache_dir() / REFRESH_STATUS
    if not fp.exists():
        return {"status": "never"}
    try:
        return json.loads(fp.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"status": "unreadable"}


def sector_rotation(days: int = 60, start: str | None = None, end: str | None = None,
                    force: bool = False) -> dict:
    """板块轮动：东财二级行业等权指数在所选时间段的累计/滚动涨跌与排名变化。"""
    cache = _cache_dir()
    curves = _rotation_curves(cache, force=force)
    series = curves.get("series") or {}
    if not series:
        return {"error": "暂无板块曲线数据", "dates": [], "industries": []}

    close_map = {}
    for ind, it in series.items():
        if len(it.get("dates") or []) == len(it.get("close") or []):
            close_map[ind] = pd.Series(it["close"], index=pd.to_datetime(it["dates"]))
    df = pd.DataFrame(close_map).sort_index()
    if df.empty:
        return {"error": "暂无板块曲线数据", "dates": [], "industries": []}

    if end:
        end_ts = pd.Timestamp(str(end))
        df = df[df.index <= end_ts]
    if start:
        start_ts = pd.Timestamp(str(start))
        df = df[df.index >= start_ts]
    elif not start and days:
        days = max(2, int(days))
        df = df.tail(days + 1)
    if len(df) < 2:
        return {"error": "所选时间段内交易日不足", "dates": [], "industries": []}

    cum = (df / df.iloc[0] - 1) * 100
    daily = df.pct_change() * 100
    roll5 = (df / df.shift(5) - 1) * 100

    rank_cum = cum.rank(axis=1, ascending=False, method="min")
    if len(rank_cum) > 1:
        rank_cum.iloc[0] = rank_cum.iloc[1]
    rank_roll = roll5.rank(axis=1, ascending=False, method="min")

    # 行业总市值（沪深主板快照口径）
    snap = em_industry.load_snapshot(cache)
    cap_df = pd.DataFrame(snap.get("universe") or [])
    if not cap_df.empty:
        cap_df["mktcap"] = cap_df["mktcap"].astype(float)
        cap_by = cap_df.groupby("industry")["mktcap"].sum().to_dict()
        members_by = cap_df.groupby("industry")["code"].count().to_dict()
    else:
        cap_by, members_by = {}, {}

    def _arr(s: pd.Series, digits: int = 2):
        return [None if pd.isna(v) else round(float(v), digits) for v in s]

    dates = [d.strftime("%Y-%m-%d") for d in df.index]
    rows = []
    for ind in df.columns:
        period_ret = float(cum[ind].iloc[-1]) if pd.notna(cum[ind].iloc[-1]) else 0.0
        ret5 = float(roll5[ind].iloc[-1]) if pd.notna(roll5[ind].iloc[-1]) else None
        r_start = rank_cum[ind].iloc[0]
        r_end = rank_cum[ind].iloc[-1]
        rows.append({
            "industry": ind,
            "members": int(members_by.get(ind, 0) or 0),
            "mktcap": round(float(cap_by.get(ind, 0) or 0), 2),
            "period_return": round(period_ret, 2),
            "return_5d": None if ret5 is None else round(ret5, 2),
            "rank_start": None if pd.isna(r_start) else int(r_start),
            "rank_end": None if pd.isna(r_end) else int(r_end),
            "rank_change": None if pd.isna(r_start) or pd.isna(r_end) else int(r_start - r_end),
            "cum": _arr(cum[ind]),
            "daily": _arr(daily[ind]),
            "rank_cum": [None if pd.isna(v) else int(v) for v in rank_cum[ind]],
            "rank_5d": [None if pd.isna(v) else int(v) for v in rank_roll[ind]],
        })
    rows.sort(key=lambda r: -r["period_return"])
    return {
        "date": curves.get("date"), "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "start": dates[0], "end": dates[-1], "days": len(dates),
        "dates": dates, "count": len(rows), "industries": rows,
    }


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
                    **_scan_events(r),
                    "code": r["code"], "name": r["name"], "industry": ind,
                    "close": r["close"], "pct": r["pct"], "asof": r["asof"],
                    "mktcap": r.get("mktcap"),
                    "bottom_status": _scan_status(b), "bottom_label": b["label"],
                    "top_status": _scan_status(r["top"]), "level": b.get("level"),
                    "correction_line": b.get("correction_line"), "fail_line": b.get("fail_line"),
                    "td_text": r["td_text"], "trend_state": r["trend_state"],
                    "trend_text": r["trend_short"], "position": ch["position"],
                    "advice": r["advice"], "verdict": r["verdict"],
                    "active_path": r["active_path"],
                })
        latest = max((r["asof"] for r in rows), default=None)
        stale = [r["code"] for r in rows if r["asof"] != latest]
        rows = [r for r in rows if r["asof"] == latest]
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
            "asof": latest, "stale": stale,
            "stats": counts, "summary": summary,
            "first_tier": first_tier, "second_tier": second_tier,
            "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

    return _memo(f"market_scan:{','.join(inds)}:{top_n}", _build, ttl=900.0, force=force)


# ---------------------------------------------------------------- 个股 / 持仓
def period_review(code: str) -> dict:
    cfg = get_config()
    index = code in {item["code"] for item in cfg["market"]["indices"]}
    if not index and not re.fullmatch(r"(00|30|60|68)\d{4}", code):
        raise ValueError("仅支持看板指数或沪深股票代码")
    symbol = code if index else to_tencent_symbol(code)
    return _memo(f"periods:{symbol}", lambda: periods.review(
        symbol, _cache_dir() / "kline", index=index, count=cfg["data"]["kline_count"]), ttl=180)


def stock_candles(code: str, period: str = "day") -> dict:
    """个股图表使用不复权K线，与结构分析的前复权日线分开缓存。"""
    periods = {"m1", "m5", "m15", "m30", "m60", "day", "week", "month"}
    if not re.fullmatch(r"\d{6}", code) or period not in periods:
        raise ValueError("股票代码或K线周期不正确")
    code6 = code
    if code6.startswith(("4", "8", "92")):
        raise ValueError("当前K线数据源不支持北交所股票")
    intraday = period.startswith("m") and period != "month"
    df = cached_kline(
        to_tencent_symbol(code6), period, 320, _cache_dir() / "kline",
        cache_hours=0.05 if intraday else get_config()["data"]["kline_cache_hours"],
        min_rows=100 if period == "day" else 1,
    )
    if df is None or df.empty:
        raise ValueError("暂无该周期的K线数据")
    df = df.sort_values("date").tail(320)
    if df["date"].isna().any() or df["date"].duplicated().any():
        raise ValueError("K线时间数据无效")
    candles = []
    for _, row in df.iterrows():
        values = [float(row[k]) for k in ("open", "high", "low", "close", "volume")]
        if not all(np.isfinite(values)) or min(values[:4]) <= 0 or values[4] < 0:
            raise ValueError("K线价格或成交量数据无效")
        candles.append({
            "date": pd.Timestamp(row["date"]).strftime("%Y-%m-%d %H:%M" if intraday else "%Y-%m-%d"),
            **dict(zip(("open", "high", "low", "close", "volume"), values)),
        })
    return {"code": code6, "period": period, "adjust": "none", "candles": candles}


def _stock_payload(cfg: dict, cache: Path, code: str, name: str | None = None,
                   asof: str | None = None, fwd_days: int = 0, simulate: bool = False,
                   force: bool = False, min_bars: int = 60) -> dict | None:
    count = cfg["data"]["kline_count"]
    hours = cfg["data"]["kline_cache_hours"]
    if asof:
        count = estimate_kline_count(asof, count)
    sym = to_tencent_symbol(code)
    df = cached_kline(sym, "day", count, cache / "kline", cache_hours=hours, force=force,
                      min_rows=(count if asof else None), qfq=True)
    if df is None or len(df) < min_bars:
        return None
    df = completed_days(df)
    sub = cut_asof(df, asof) if asof else df
    if sub is None or len(sub) < min_bars:
        return None
    res = analyze(sub.tail(cfg["data"]["kline_count"]), name or code, code)
    closes = sub["close"].to_numpy()
    payload = {
        "code": code, "name": res["name"], "asof": res["asof"], "close": res["close"], "adjust": "qfq",
        "pct": res["pct"], "pct30": period_return(closes, 30), "pct60": period_return(closes, 60),
        "pct120": period_return(closes, 120),
        "dif": res["dif"], "dea": res["dea"], "bar": res["bar"],
        "bar_color": res["bar_color"], "dif_sig2": res["dif_sig2"],
        "ma": res["ma"], "bull": res["bull"], "above20": res["above20"], "above60": res["above60"],
        "vol_ratio_5_20": res["vol_ratio_5_20"], "volume_ratio": res["volume_ratio"],
        "trend_event": res["trend_event"], "bars": res["bars"],
        "bottom": res["bottom"], "top": res["top"],
        "bottom_status": _scan_status(res["bottom"]), "bottom_label": res["bottom"]["label"],
        "top_status": _scan_status(res["top"]), "level": res["bottom"].get("level"),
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


def stock_quote(code: str) -> dict:
    """个股行情与估值快照（腾讯）：总/流通市值、动态PE、PE(TTM)、PB。"""
    code = str(code).strip()
    match = CODE_RE.match(code)
    if not match:
        raise ValueError(f"代码格式不正确：{code}")
    code6 = match.group(1)

    def _build():
        sym = to_tencent_symbol(code6)
        try:
            quotes = fetch_quotes([sym])
        except Exception as e:  # noqa: BLE001
            return {"code": code6, "error": f"行情获取失败：{e}"}
        q = quotes.get(sym)
        if not q:
            return {"code": code6, "error": "未取得实时行情"}
        return {
            "code": code6, "name": q.get("name"), "price": q.get("price"), "pct": q.get("pct"),
            "mktcap": q.get("mktcap"), "float_mktcap": q.get("float_mktcap"),
            "pe_dynamic": q.get("pe_dynamic"), "pe_ttm": q.get("pe_ttm"), "pb": q.get("pb"),
            "time": q.get("time"), "source": "腾讯行情",
        }

    return _memo(f"stock_quote:{code6}", _build, ttl=30.0)


def stock_fundamentals(code: str, force: bool = False) -> dict:
    """个股基本面摘要（毛利率/净利率/ROE、应收/合同负债、现金流与再融资、分红回购）。"""
    return fundamentals.stock_fundamentals(code, force=force)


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
        quotes = fetch_quotes([to_tencent_symbol(c) for c in codes]) if codes and not asof else {}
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
        items.append(payload)

    return {
        "count": len(items), "unresolved": unresolved, "items": items,
        "asof": asof, "fwd_days": fwd_days, "simulate": bool(simulate),
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
