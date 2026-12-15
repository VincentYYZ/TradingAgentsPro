"""Local dashboard state. GET is offline; explicit POST refreshes public quotes."""

from __future__ import annotations

import copy
import json
import math
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, time as clock_time
from pathlib import Path

import pandas as pd
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from scripts.factor_intraday import (
    INDEX_LABELS,
    VALID_SCALES,
    analyze_intraday,
    is_index_symbol,
    load_minute_bars,
    normalize_symbol,
    symbol_label,
)
from scripts.factor_live_model import SHANGHAI, estimate, is_session, replay, spec_from
from scripts.factor_search import ROOT
from scripts.factor_search_data import NAMES, TARGET, load_panel, validate_panel
from scripts.factor_profiles import PROFILES, SUGON, get_profile
from tradingagents.xu.datasource import fetch_kline, fetch_quotes

ASSETS = Path(__file__).parent / "factor_dashboard_assets"
CUSTOM_TARGETS_FILE = ROOT / "data_cache_factor_live" / "custom_targets.json"
STOCK_LIST_FILE = ROOT / "data_cache_xu" / "stock_list.csv"
SUGGEST_URL = "https://smartbox.gtimg.cn/s3/?q={query}&t=all"
_stock_list_cache: dict = {"mtime": None, "rows": []}
_custom_lock = threading.Lock()
router = APIRouter()


def clean(value):
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


class Dashboard:
    def __init__(self, reports: Path | None = None, cache: Path | None = None,
                 quote_fetcher=fetch_quotes, history_loader=load_panel,
                 clock=None, *, target: str = TARGET):
        self.profile = get_profile(target)
        self.target = self.profile.target
        report_root = ROOT / "reports" / "factor_search"
        reports = reports or (report_root if self.profile == SUGON else report_root / self.target)
        paths = [p for p in reports.glob("*/summary.json")
                 if (p.parent / "report.html").exists()]
        if not paths:
            raise ValueError("没有已完成的模型实验，请先运行组合搜索")
        paths = [p for p in paths if json.loads(p.read_text(encoding="utf-8"))
                 ["experiment"].get("target", TARGET) == self.target]
        if not paths:
            raise ValueError(f"{self.profile.name}尚无独立模型，不能借用其他标的配置")
        self.source = max(paths, key=lambda p: p.stat().st_mtime)
        self.summary = json.loads(self.source.read_text(encoding="utf-8"))
        self.panel = validate_panel(pd.read_csv(
            self.source.parent / "prices.csv", index_col=0, parse_dates=True
        ), self.target)
        self._check_columns(self.panel)
        live_root = ROOT / "data_cache_factor_live"
        self.cache = cache or (live_root if self.profile == SUGON else live_root / self.target)
        self.quote_fetcher, self.history_loader = quote_fetcher, history_loader
        self.clock = clock or (lambda: datetime.now(SHANGHAI))
        self.lock = threading.Lock()
        self.quotes, self.fetched_at, self.last_attempt = {}, None, 0.0
        self.refresh_error, self.history_error = None, None
        self.history_synced_at = None
        self._history_requested_end = None
        self._history = replay(self.panel, self.summary, self.clock())
        self._payload = None
        saved = self.cache / "latest_prices.csv"
        metadata = self.cache / "latest_prices.json"
        if saved.exists() and metadata.exists():
            try:
                meta = json.loads(metadata.read_text(encoding="utf-8"))
                if meta["model_id"] == self.source.parent.name:
                    candidate = validate_panel(pd.read_csv(saved, index_col=0, parse_dates=True),
                                               self.target)
                    self._check_columns(candidate)
                    if candidate.index.max() >= self.panel.index.max():
                        self.panel = candidate
                        self._history = replay(candidate, self.summary, self.clock())
                        self.history_synced_at = meta["synced_at"]
            except (ValueError, OSError, KeyError):
                pass

    def _check_columns(self, panel):
        for mode in ("nowcast", "forecast"):
            for code in spec_from(self.summary["results"][mode]).factors:
                if code == self.target:
                    raise ValueError("目标股票不能同时作为解释因子")
                if code not in panel:
                    raise ValueError(f"日线缺少必要因子 {NAMES.get(code, code)}")

    def _sync(self, end: str, now: datetime, force: bool):
        cutoff = pd.Timestamp(now.date())
        if now.time() < clock_time(15, 10):
            cutoff -= pd.Timedelta(days=1)
        bound = str(min(pd.Timestamp(end), cutoff).date())
        if not force and (self._history_requested_end == bound
                          or self.panel.index.max() >= pd.Timestamp(bound)):
            self._history_requested_end = bound
            return
        panel, _ = self.history_loader(
            self.summary["experiment"]["start"], bound, self.cache / "daily",
            offline=False, refresh=True, progress=lambda _: None,
            profile=self.profile,
        )
        panel = panel.loc[panel.index <= pd.Timestamp(bound)]
        self._check_columns(panel)
        history = replay(panel, self.summary, now)
        self.cache.mkdir(parents=True, exist_ok=True)
        panel.to_csv(self.cache / "latest_prices.csv", index_label="date")
        (self.cache / "latest_prices.json").write_text(json.dumps({
            "model_id": self.source.parent.name, "target": self.target,
            "synced_at": now.isoformat(),
        }), encoding="utf-8")
        self.panel, self._history = panel, history
        self.history_synced_at = now.isoformat()
        self._history_requested_end = bound

    def _build(self, now: datetime) -> dict:
        live = estimate(self.panel, self.summary, self.quotes, now, self.history_error)
        if self.refresh_error:
            live["warnings"].insert(0, self.refresh_error)
            live["nowcast"], live["forecast"] = None, None
        live.update(refresh_ok=self.refresh_error is None and bool(live["quote_time"]),
                    fetched_at=self.fetched_at)
        models = {
            mode: {**self.summary["results"][mode]["winner"],
                   "factors_named": [NAMES.get(c, c) for c in
                                     self.summary["results"][mode]["winner"]["factors"]]}
            for mode in ("nowcast", "forecast")
        }
        return clean({
            "server_time": now.isoformat(), "model_id": self.source.parent.name,
            "target": self.profile.public(),
            "models": models, "history": self._history, "live": live,
            "history_synced_at": self.history_synced_at,
            "history_price_basis": "腾讯前复权；最新报价为交易所行情价格",
            "report_url": ("/factor-search/" +
                           ("" if self.profile == SUGON else self.target + "/") +
                           f"{self.source.parent.name}/report.html"),
            "refresh_min_seconds": 10,
            "notes": [
                "蓝线为同期估计，不是提前预测；橙线用前一交易日因子独立训练预测。",
                "价格视图逐日用真实昨收作锚，视觉贴合不代表预测能力；累计视图从共同起点连乘估计收益。",
                "日线模型盘中仅供参考，未做分钟级验证；请结合该标的收益误差与零收益基线评估。",
                "自动刷新默认30秒，可手动关闭；仅页面可见时获取行情；无交易操作。",
            ],
        })

    def snapshot(self) -> dict:
        with self.lock:
            return copy.deepcopy(self._build(self.clock()))

    def refresh(self, sync_history: bool = False) -> dict:
        with self.lock:
            # Coalesce requests across all browser tabs, including upstream failures.
            if time.monotonic() - self.last_attempt < 10 and self._payload is not None:
                result = copy.deepcopy(self._payload)
                result["throttled"] = True
                return result
            self.last_attempt = time.monotonic()
            now = self.clock()
            self.refresh_error = None
            try:
                quotes = self.quote_fetcher(list(self.panel.columns))
                if self.target not in quotes:
                    raise ValueError(f"腾讯接口未返回{self.profile.name}行情")
                self.quotes, self.fetched_at = quotes, now.isoformat()
                stamp = datetime.strptime(str(quotes[self.target]["time"]), "%Y%m%d%H%M%S")
                try:
                    self._sync(str(stamp.date()), now, sync_history)
                    self.history_error = None
                except (ValueError, RuntimeError, OSError, KeyError) as exc:
                    self.history_error = f"最新完整日线同步失败：{exc}"
            except (ValueError, RuntimeError, OSError, KeyError) as exc:
                self.refresh_error = f"行情刷新失败，保留上次时间和历史图：{exc}"
            self._payload = self._build(now)
            return copy.deepcopy(self._payload)


_dashboard = None
_dashboards = {}
_init_lock = threading.Lock()


def dashboard(target: str = TARGET) -> Dashboard:
    global _dashboard
    profile = get_profile(target)
    with _init_lock:
        if profile != SUGON:
            if profile.target not in _dashboards:
                _dashboards[profile.target] = Dashboard(target=profile.target)
            return _dashboards[profile.target]
        if _dashboard is None:
            _dashboard = Dashboard()
    return _dashboard


class RefreshRequest(BaseModel):
    sync_history: bool = False
    target: str = TARGET


def requested_profile(target: str):
    try:
        return get_profile(target)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/api/dashboard/targets")
def dashboard_targets():
    return {"targets": [profile.public() for profile in PROFILES.values()]}


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard_page():
    return HTMLResponse((ASSETS / "index.html").read_text(encoding="utf-8"))


@router.get("/api/dashboard")
def dashboard_snapshot(target: str = TARGET):
    profile = requested_profile(target)
    try:
        return JSONResponse(dashboard(profile.target).snapshot(), headers={"Cache-Control": "no-store"})
    except (ValueError, OSError, KeyError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=503)


@router.post("/api/dashboard/refresh")
def dashboard_refresh(request: RefreshRequest):
    profile = requested_profile(request.target)
    try:
        return JSONResponse(dashboard(profile.target).refresh(request.sync_history),
                            headers={"Cache-Control": "no-store"})
    except (ValueError, OSError, KeyError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=503)


class AddCustomTargetRequest(BaseModel):
    code: str = ""
    name: str = ""


def _custom_path(path: Path | None = None) -> Path:
    return path or CUSTOM_TARGETS_FILE


def load_custom_targets(path: Path | None = None) -> list[dict]:
    target_path = _custom_path(path)
    with _custom_lock:
        if not target_path.exists():
            return []
        try:
            raw = json.loads(target_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(raw, list):
            return []
        cleaned = []
        seen = set()
        for item in raw:
            if not isinstance(item, dict) or not item.get("target"):
                continue
            code = str(item["target"]).lower()
            if code in PROFILES or code in seen:
                continue
            seen.add(code)
            cleaned.append({
                "key": code,
                "target": code,
                "name": str(item.get("name") or NAMES.get(code, code)),
                "factor_count": 0,
                "custom": True,
            })
        return cleaned


def save_custom_targets(items: list[dict], path: Path | None = None) -> None:
    target_path = _custom_path(path)
    with _custom_lock:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def resolve_symbol_name(symbol: str, *, allow_fetch: bool = False,
                        quote_fetcher=None, path: Path | None = None) -> str:
    if symbol in PROFILES:
        return PROFILES[symbol].name
    if symbol in INDEX_LABELS:
        return INDEX_LABELS[symbol]
    if symbol in NAMES:
        return NAMES[symbol]
    for item in load_custom_targets(path):
        if item["target"] == symbol and item.get("name") and item["name"] != symbol:
            return item["name"]
    if allow_fetch:
        try:
            q = (quote_fetcher or fetch_quotes)([symbol]).get(symbol, {})
            if q.get("name"):
                return str(q["name"]).strip()
        except Exception:
            pass
    return symbol_label(symbol)


def _load_stock_list(path: Path | None = None) -> list[dict]:
    """本地 A 股名称表（code 为 6 位无前缀），按文件 mtime 缓存。"""
    target = path or STOCK_LIST_FILE
    try:
        mtime = target.stat().st_mtime
    except OSError:
        return []
    if _stock_list_cache["mtime"] == mtime and _stock_list_cache["rows"]:
        return _stock_list_cache["rows"]
    try:
        df = pd.read_csv(target, dtype={"code": str})
    except (OSError, ValueError):
        return []
    if "code" not in df.columns or "name" not in df.columns:
        return []
    rows = [
        {"code": str(c).strip().zfill(6), "name": str(n).strip()}
        for c, n in zip(df["code"], df["name"])
        if str(n).strip()
    ]
    _stock_list_cache.update(mtime=mtime, rows=rows)
    return rows


def fetch_tencent_suggest(query: str, timeout: int = 8) -> list[dict]:
    """腾讯 smartbox 名称联想（支持模糊/简称）。"""
    url = SUGGEST_URL.format(query=urllib.parse.quote(query))
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    match = re.search(r'v_hint="([^"]*)"', raw)
    if not match or not match.group(1):
        return []
    try:
        decoded = json.loads(f'"{match.group(1)}"')
    except ValueError:
        decoded = match.group(1)
    out = []
    for chunk in decoded.split("^"):
        parts = chunk.split("~")
        if len(parts) < 3:
            continue
        market, code, name = parts[0].lower(), parts[1].strip(), parts[2].strip()
        if not code.isdigit() or len(code) != 6:
            continue
        kind = parts[4] if len(parts) > 4 else ""
        if kind and not kind.startswith(("GP", "ZS", "ETF", "LOF")):
            continue
        out.append({"code": code, "name": name, "market": market,
                    "target": f"{market}{code}" if market in ("sh", "sz", "bj") else f"sh{code}"})
    return out


def search_stocks_by_name(query: str, limit: int = 10, *, path: Path | None = None,
                          suggest_fetcher=None) -> list[dict]:
    """按名称搜索 A 股：本地全量表精确/前缀/包含匹配，再叠加腾讯联想补充。"""
    text = (query or "").strip()
    if not text:
        return []
    local = _load_stock_list(path)
    scored: list[tuple[int, dict]] = []
    seen = set()
    if local:
        for tier, test in ((0, lambda n: n == text),
                           (1, lambda n: n.startswith(text)),
                           (2, lambda n: n.endswith(text)),
                           (3, lambda n: text in n)):
            for row in local:
                if row["name"] in seen or not test(row["name"]):
                    continue
                try:
                    target = normalize_symbol(row["code"])
                except ValueError:
                    continue
                seen.add(row["name"])
                scored.append((tier, {"code": row["code"], "name": row["name"],
                                      "target": target, "market": target[:2],
                                      "source": "local"}))
            if scored:
                break
    if len(scored) < limit:
        try:
            remote = (suggest_fetcher or fetch_tencent_suggest)(text)
        except Exception:
            remote = []
        for item in remote:
            key = (item["name"], item["target"])
            if any((s[1]["name"], s[1]["target"]) == key for s in scored):
                continue
            tier = (0 if item["name"] == text else 1 if item["name"].startswith(text)
                    else 2 if item["name"].endswith(text) else 3)
            scored.append((tier, {**item, "source": "tencent"}))
            if len(scored) >= limit:
                break
    scored.sort(key=lambda pair: (pair[0], len(pair[1]["name"])))
    return [item for _, item in scored[:limit]]


def build_custom_snapshot(
    symbol: str,
    *,
    fetch_live: bool = True,
    quote_fetcher=None,
    kline_fetcher=None,
    path: Path | None = None,
    clock=None,
) -> dict:
    q_fn = quote_fetcher or fetch_quotes
    k_fn = kline_fetcher or fetch_kline
    now = (clock or (lambda: datetime.now(SHANGHAI)))()
    name = resolve_symbol_name(symbol, allow_fetch=fetch_live, quote_fetcher=q_fn, path=path)
    df = k_fn(symbol, "day", 120)
    if df is None or df.empty:
        raise ValueError(f"未获取到 {symbol} 日线行情")
    df = df.copy()
    df["date_str"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    df = df.sort_values("date_str").drop_duplicates(subset=["date_str"], keep="last").reset_index(drop=True)

    points = [
        {
            "date": row.date_str,
            "actual": float(row.close),
            "nowcast": None,
            "forecast": None,
            "nowcast_curve": None,
            "forecast_curve": None,
        }
        for row in df.itertuples(index=False)
    ]

    live_payload = {
        "quotes": [],
        "nowcast": None,
        "forecast": None,
        "warnings": ["当前为自选添加股票，未配置多因子回归模型；已为您展示真实价格曲线与下方多周期量价关系。"],
        "quote_time": None,
        "market_status": "已保存历史收盘" if not fetch_live else "非连续竞价时段 / 最近行情",
        "actual_price": points[-1]["actual"] if points else None,
        "actual_change_pct": None,
        "refresh_ok": False,
        "fetched_at": None,
    }
    if len(points) >= 2 and points[-2]["actual"]:
        live_payload["actual_change_pct"] = (points[-1]["actual"] / points[-2]["actual"] - 1.0) * 100.0

    if fetch_live:
        try:
            q = q_fn([symbol]).get(symbol)
            if q and q.get("price") and q.get("prev_close"):
                stamp = datetime.strptime(str(q["time"]), "%Y%m%d%H%M%S").replace(tzinfo=SHANGHAI)
                price = float(q["price"])
                prev_close = float(q["prev_close"])
                live_payload.update({
                    "actual_price": price,
                    "actual_change_pct": (price / prev_close - 1.0) * 100.0 if prev_close > 0 else None,
                    "quote_time": stamp.isoformat(),
                    "market_status": "交易时段行情" if is_session(now) else "非连续竞价时段 / 最近行情",
                    "refresh_ok": True,
                    "fetched_at": now.isoformat(),
                })
                if q.get("name"):
                    name = str(q["name"]).strip()
        except Exception as exc:
            live_payload["warnings"].append(f"实时报价获取失败，保留历史收盘：{exc}")

    return clean({
        "server_time": now.isoformat(),
        "model_id": None,
        "has_model": False,
        "target": {"key": symbol, "target": symbol, "name": name, "factor_count": 0, "custom": True},
        "models": None,
        "history": {
            "points": points,
            "metrics": None,
            "start": points[0]["date"] if points else "",
            "end": points[-1]["date"] if points else "",
            "quote_overlay": False,
        },
        "live": live_payload,
        "history_synced_at": now.isoformat(),
        "history_price_basis": "腾讯日K线；最新报价为交易所行情价格",
        "report_url": None,
        "refresh_min_seconds": 10,
        "notes": [],
    })


@router.get("/api/dashboard/custom-targets")
def get_custom_targets():
    return {"stocks": load_custom_targets()}


@router.get("/api/dashboard/stock-search")
def stock_search(q: str = Query(""), limit: int = Query(10)):
    return {"query": q, "results": search_stocks_by_name(q, limit=max(1, min(limit, 20)))}


@router.post("/api/dashboard/custom-targets")
def add_custom_target(request: AddCustomTargetRequest):
    code = (request.code or "").strip()
    name_input = (request.name or "").strip()
    if not code and name_input:
        hits = search_stocks_by_name(name_input, limit=8)
        if not hits:
            raise HTTPException(status_code=422, detail=f"未找到名称为“{name_input}”的股票，请换个关键词或直接填代码")
        exact = [h for h in hits if h["name"] == name_input]
        if len(exact) == 1:
            code = exact[0]["code"]
        elif len(hits) == 1:
            code = hits[0]["code"]
        else:
            return JSONResponse({"error": f"“{name_input}”匹配到多只股票，请选择", "candidates": hits},
                                status_code=409)
    if not code:
        raise HTTPException(status_code=422, detail="请输入股票名称（或代码）")
    try:
        symbol = normalize_symbol(code)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if is_index_symbol(symbol):
        raise HTTPException(status_code=422, detail="指数请直接使用右侧快捷切换按钮查看量价关系")
    if symbol in PROFILES:
        return {
            "ok": True,
            "builtin": True,
            "stock": PROFILES[symbol].public(),
            "stocks": load_custom_targets(),
        }
    custom_name = name_input
    if not custom_name:
        custom_name = resolve_symbol_name(symbol, allow_fetch=True)
    if custom_name == symbol:
        # Validate that the symbol actually has quotes/kline before saving garbage codes
        try:
            df = fetch_kline(symbol, "day", 5)
            if df is None or df.empty:
                raise ValueError("未查到该证券行情")
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"未识别到有效股票 {symbol}：{exc}") from exc

    items = load_custom_targets()
    entry = {"key": symbol, "target": symbol, "name": custom_name, "factor_count": 0, "custom": True}
    updated = [x for x in items if x["target"] != symbol]
    updated.append(entry)
    save_custom_targets(updated)
    return {"ok": True, "builtin": False, "stock": entry, "stocks": updated}


@router.delete("/api/dashboard/custom-targets/{target}")
def delete_custom_target(target: str):
    try:
        symbol = normalize_symbol(target)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    items = load_custom_targets()
    updated = [x for x in items if x["target"] != symbol]
    save_custom_targets(updated)
    return {"ok": True, "stocks": updated}


@router.get("/api/dashboard/custom-snapshot")
def custom_dashboard_snapshot(target: str):
    try:
        symbol = normalize_symbol(target)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        return JSONResponse(build_custom_snapshot(symbol, fetch_live=True), headers={"Cache-Control": "no-store"})
    except (ValueError, OSError, RuntimeError, KeyError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=503)


@router.post("/api/dashboard/custom-refresh")
def custom_dashboard_refresh(request: RefreshRequest):
    try:
        symbol = normalize_symbol(request.target)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        return JSONResponse(build_custom_snapshot(symbol, fetch_live=True), headers={"Cache-Control": "no-store"})
    except (ValueError, OSError, RuntimeError, KeyError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=503)


@router.get("/api/intraday/kline")
def intraday_kline(
    target: str = TARGET,
    scale: int = Query(60),
    start: str | None = Query(None),
    end: str | None = Query(None),
    days: int | None = Query(None, description="只返回最近N个交易日，优先于start/end"),
    force: bool = Query(False),
):
    if scale not in VALID_SCALES:
        raise HTTPException(status_code=422, detail=f"周期仅支持 {VALID_SCALES} 分钟")
    if days is not None and not 1 <= days <= 400:
        raise HTTPException(status_code=422, detail="days 需在 1~400 之间")
    try:
        symbol = normalize_symbol(target)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        raw_bars, meta = load_minute_bars(symbol, scale, force=force)
        resolved_name = resolve_symbol_name(symbol, allow_fetch=False)
        payload = analyze_intraday(raw_bars, symbol, scale, start_date=start, end_date=end, meta=meta,
                                   name=resolved_name, last_days=days)
        return JSONResponse(clean(payload), headers={"Cache-Control": "no-store"})
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)
    except (OSError, RuntimeError, KeyError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=503)
