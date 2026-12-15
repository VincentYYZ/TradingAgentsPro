# -*- coding: utf-8 -*-
"""宏观数据看板 service：按「关注哪些.md」的监测体系组织各 section 数据。

Section 列表（对应前端页面卡片区）：
- overseas   海外环境（美元/汇率/美债/纳指/SOX/VIX/A50/恒指/中概/铜油/联邦基金期货）
- cn_market  国内大盘（指数快照/两市成交额/涨跌家数/涨停池/上证走势）
- futures    机构行为·期指（IF/IH/IC/IM 前20席位多空持仓 + 主力连续基差）
- funds      资金面（两融余额/宽基ETF份额/北向资金）
- options    期权（QVIX 隐含波动率 + 股指期权 PCR）
- rates      银行间利率（FR/FDR 回购定盘利率，DR007 定盘口径）
- macro_monthly 宏观月度（社融增量 / M1·M2 同比）
- flows      板块资金流（东财行业主力净流入）
- holders    产业资本（回购 / 高管股东增减持，full=true 时才拉全量增减持）
- valuation  指数估值（中证指数官网 PE/股息率）

缓存策略：进程内 TTL memo（默认 5~10 分钟，可通过 force=true 绕过）+ 少量磁盘缓存
（月度宏观/估值/增减持等低频大数据）。ETF 份额维护每日快照历史，用于计算区间变化。
"""
from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from tradingagents.dataflows.trade_calendar import cn_today_str, previous_cn_trading_day
from tradingagents.macro import fetchers as F

CACHE_DIR = Path(os.getenv("MACRO_CACHE_DIR", str(Path(__file__).resolve().parents[2] / "data_cache_macro")))

_MEMO: dict[str, tuple[float, object]] = {}
_MEMO_LOCK = threading.Lock()


def _memo(key: str, ttl: float, fn, force: bool = False):
    now = time.time()
    with _MEMO_LOCK:
        hit = _MEMO.get(key)
        if hit and not force and hit[0] > now:
            return hit[1]
    val = fn()
    with _MEMO_LOCK:
        _MEMO[key] = (now + ttl, val)
    return val


def memo_clear(prefix: str | None = None) -> int:
    with _MEMO_LOCK:
        keys = [k for k in _MEMO if not prefix or k.startswith(prefix)]
        for k in keys:
            _MEMO.pop(k, None)
    return len(keys)


def _now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _f(x, nd: int | None = None):
    try:
        v = float(x)
        if pd.isna(v):
            return None
        return round(v, nd) if nd is not None else v
    except (TypeError, ValueError):
        return None


def _dstr(x) -> str | None:
    try:
        ts = pd.Timestamp(x)
        if pd.isna(ts):
            return None
        return ts.strftime("%Y-%m-%d")
    except Exception:  # noqa: BLE001
        return None


def _num(df: pd.DataFrame, col: str) -> pd.Series:
    """安全取数值列（列不存在时返回空 Series，避免 pd.to_numeric(None) 标量坑）。"""
    if col not in df.columns:
        return pd.Series(dtype="float64")
    return pd.to_numeric(df[col], errors="coerce")


def _trade_dates_back(n: int = 6) -> list[str]:
    """从今天起往回 n 个交易日（含今天）。"""
    out, d = [], cn_today_str()
    for _ in range(n):
        out.append(d)
        d = previous_cn_trading_day(d)
    return out


def _spark(closes, dates, n: int = 60) -> list[dict]:
    pairs = list(zip(dates, closes))[-n:]
    out = []
    for d, v in pairs:
        ds = _dstr(d)
        fv = _f(v)
        if ds and fv is not None:
            out.append({"d": ds[5:], "v": fv})
    return out


def _disk_path(name: str) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR / f"{name}.json"


def _disk_load(name: str, ttl_hours: float | None):
    fp = _disk_path(name)
    if not fp.exists():
        return None
    if ttl_hours is not None and (time.time() - fp.stat().st_mtime) > ttl_hours * 3600:
        return None
    try:
        return json.loads(fp.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _disk_save(name: str, val) -> None:
    try:
        _disk_path(name).write_text(json.dumps(val, ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


# ================================================================ 1. 海外环境
OVERSEAS_ITEMS = [
    {"key": "dxy", "name": "美元指数", "symbol": "DX-Y.NYB", "unit": ""},
    {"key": "cnh", "name": "美元/离岸人民币", "symbol": "CNH=X", "unit": ""},
    {"key": "ust10y", "name": "美债10Y收益率", "symbol": "^TNX", "unit": "%"},
    {"key": "ndx", "name": "纳斯达克100", "symbol": "^NDX", "unit": ""},
    {"key": "sox", "name": "费城半导体SOX", "symbol": "^SOX", "unit": ""},
    {"key": "vix", "name": "VIX恐慌指数", "symbol": "^VIX", "unit": ""},
    {"key": "a50", "name": "富时中国A50期货", "symbol": "XIN9.FGI", "unit": ""},
    {"key": "hsi", "name": "恒生指数", "symbol": "^HSI", "unit": ""},
    {"key": "hstech", "name": "恒生科技(ETF代理)", "symbol": "3033.HK", "unit": "", "note": "以 3033.HK 代理"},
    {"key": "hxc", "name": "中概互联ETF(KWEB)", "symbol": "KWEB", "unit": "", "note": "以 KWEB 代理中概股"},
    {"key": "copper", "name": "COMEX铜", "symbol": "HG=F", "unit": "美元/磅"},
    {"key": "oil", "name": "WTI原油", "symbol": "CL=F", "unit": "美元/桶"},
    {"key": "fedfund", "name": "联邦基金期货(近月)", "symbol": "ZQ=F", "unit": "", "extra": "implied"},
]


def _mk_overseas_item(it: dict, closes, dates, note: str | None = None) -> dict | None:
    closes = [c for c in closes if c is not None]
    if len(closes) < 2:
        return None
    value, prev = float(closes[-1]), float(closes[-2])
    item = {
        "key": it["key"], "name": it["name"], "symbol": it["symbol"], "unit": it.get("unit", ""),
        "value": _f(value, 4), "prev": _f(prev, 4),
        "pct": _f((value / prev - 1) * 100, 2) if prev else None,
        "date": _dstr(dates[-1]),
        "spark": _spark(closes, dates),
    }
    note = note or it.get("note")
    if note:
        item["note"] = note
    if it.get("extra") == "implied":
        item["extra"] = {"implied_rate": _f(100 - value, 3)}
    return item


def _overseas_fallback(it: dict) -> dict | None:
    """特定标的的降级源（yfinance 对 FX/指数期货类符号只返回单行报价）。"""
    try:
        if it["key"] == "cnh":
            df = F.fetch_forex_hist("USDCNH")
            df = df.copy()
            df["_v"] = pd.to_numeric(df["最新价"], errors="coerce")
            df = df.dropna(subset=["_v"])
            return _mk_overseas_item({**it, "symbol": "USDCNH(东财)"}, df["_v"].tolist(),
                                     [_dstr(x) for x in df["日期"]], note="yfinance 不可用，降级东财外汇日线")
        if it["key"] == "a50":
            df = F.fetch_sina_hf_kline("CHA50CFD")
            df = df.copy()
            df["_v"] = pd.to_numeric(df["close"], errors="coerce")
            df = df.dropna(subset=["_v"])
            return _mk_overseas_item({**it, "symbol": "CHA50CFD(新浪)"}, df["_v"].tolist(),
                                     [_dstr(x) for x in df["date"]], note="yfinance 不可用，降级新浪外盘期货")
    except Exception:  # noqa: BLE001
        return None
    return None


def _overseas_build() -> dict:
    symbols = [it["symbol"] for it in OVERSEAS_ITEMS]
    data = F.fetch_overseas_all(symbols, days=120, workers=4)

    prev_disk = _disk_load("overseas", ttl_hours=None) or {}
    prev_map = {it["key"]: it for it in prev_disk.get("items", [])}

    items, errors = [], []
    for it in OVERSEAS_ITEMS:
        df = data.get(it["symbol"])
        item = None
        if df is not None and not df.empty:
            closes = df["Close"].dropna()
            item = _mk_overseas_item(it, closes.tolist(), [str(i) for i in closes.index])
        if item is None:
            item = _overseas_fallback(it)
        if item is None:
            old = prev_map.get(it["key"])
            if old:
                old = dict(old)
                old["stale"] = True
                items.append(old)
            errors.append(it["symbol"])
            continue
        items.append(item)

    result = {"updated": _now_str(), "items": items, "errors": errors}
    # 总是落盘（含 stale 兜底项）：下次某标的拉取失败时可用上次的值续显
    if items:
        _disk_save("overseas", result)
    return result


def overseas(force: bool = False) -> dict:
    return _memo("overseas", 600, _overseas_build, force=force)


# ================================================================ 2. 国内大盘
def _breadth_build() -> dict:
    """涨跌家数：新浪全市场列表（全量分页，缓存 6 分钟），失败降级东财全市场行情（慢）。"""
    up = down = flat = total = None
    try:
        lst = F.fetch_stock_list_full(CACHE_DIR, cache_hours=0.1)
        if lst is not None and not lst.empty:
            pct = pd.to_numeric(lst["pct"], errors="coerce").dropna()
            up, down, flat, total = int((pct > 0).sum()), int((pct < 0).sum()), int((pct == 0).sum()), int(len(pct))
            limit_down = int((pct <= -9.8).sum())
    except Exception:  # noqa: BLE001
        pass

    if total is None or total < 1000:
        df = F.fetch_breadth_spot()
        if df is None or df.empty:
            raise RuntimeError("全市场行情为空")
        pct = pd.to_numeric(df.get("涨跌幅"), errors="coerce").dropna()
        up, down, flat, total = int((pct > 0).sum()), int((pct < 0).sum()), int((pct == 0).sum()), int(len(pct))
        limit_down = int((pct <= -9.8).sum())

    limit_up, zt_lianban = None, None
    try:
        zt = F.fetch_zt_pool(cn_today_str())
        if zt is not None and not zt.empty:
            limit_up = int(len(zt))
            if "连板数" in zt.columns:
                lb = pd.to_numeric(zt["连板数"], errors="coerce").fillna(1)
                zt_lianban = int((lb >= 2).sum())
    except Exception:  # noqa: BLE001
        pass

    return {
        "date": cn_today_str(),
        "up": up, "down": down, "flat": flat, "total": total,
        "limit_up": limit_up, "limit_up_lianban": zt_lianban,
        "limit_down": limit_down,
    }


def _cn_market_build() -> dict:
    quotes = F.fetch_index_quotes()
    indices = []
    for code, name in F.INDEX_QUOTES:
        q = quotes.get(code)
        if not q:
            continue
        indices.append({
            "code": code, "name": name, "price": _f(q.get("price"), 2), "pct": _f(q.get("pct"), 2),
            "amount": _f((q.get("amount") or 0) / 1e4, 0),  # 万元 -> 亿元
        })

    sh = next((i for i in indices if i["code"] == "sh000001"), None)
    sz = next((i for i in indices if i["code"] == "sz399001"), None)
    turnover = {
        "sh": sh["amount"] if sh else None,
        "sz": sz["amount"] if sz else None,
        "total": _f((sh["amount"] if sh else 0) + (sz["amount"] if sz else 0), 0),
    }

    breadth = None
    breadth_error = None
    try:
        breadth = _memo("breadth", 120, _breadth_build)
    except Exception as e:  # noqa: BLE001
        breadth_error = f"{type(e).__name__}: {e}"

    trend = None
    try:
        k = F.fetch_index_kline("sh000001", 90)
        trend = {
            "code": "sh000001", "name": "上证指数",
            "points": _spark(k["close"].values, [str(x) for x in k["date"].values], n=90),
        }
    except Exception:  # noqa: BLE001
        pass

    return {
        "updated": _now_str(), "indices": indices, "turnover": turnover,
        "breadth": breadth, "breadth_error": breadth_error, "trend": trend,
    }


def cn_market(force: bool = False) -> dict:
    return _memo("cn_market", 120, _cn_market_build, force=force)


# ================================================================ 3. 期指（持仓 + 基差）
VARIETIES = [
    ("IF", "沪深300", "sh000300"),
    ("IH", "上证50", "sh000016"),
    ("IC", "中证500", "sh000905"),
    ("IM", "中证1000", "sh000852"),
]


def _latest_rank_table() -> tuple[str | None, dict]:
    for d in _trade_dates_back(6):
        try:
            tbl = F.fetch_cffex_rank_table(d)
        except Exception:  # noqa: BLE001
            continue
        if tbl:
            # 过滤出含有效数据的合约
            valid = {k: v for k, v in tbl.items() if isinstance(v, pd.DataFrame) and not v.empty}
            if valid:
                return d, valid
    return None, {}


def _positions_build() -> dict:
    date, table = _latest_rank_table()
    if not table:
        raise RuntimeError("中金所持仓排名暂无数据")

    varieties = []
    for code, name, _idx in VARIETIES:
        contracts = {k: v for k, v in table.items() if str(k).upper().startswith(code)}
        if not contracts:
            continue
        # 主力合约 = 席位成交量合计最大
        main_key, main_df = max(
            contracts.items(),
            key=lambda kv: pd.to_numeric(kv[1].get("vol"), errors="coerce").fillna(0).sum(),
        )
        df = main_df.copy()
        df["_rank"] = pd.to_numeric(df.get("rank"), errors="coerce")
        df = df[df["_rank"].between(1, 20)]

        def _s(col):
            return _num(df, col).fillna(0)

        long_total = _f(_s("long_open_interest").sum(), 0)
        short_total = _f(_s("short_open_interest").sum(), 0)
        long_chg = _f(_s("long_open_interest_chg").sum(), 0)
        short_chg = _f(_s("short_open_interest_chg").sum(), 0)
        net_short = _f((short_total or 0) - (long_total or 0), 0)
        net_short_chg = _f((short_chg or 0) - (long_chg or 0), 0)

        seats = []
        seat_df = df.sort_values("short_open_interest", ascending=False).head(8)
        for _, r in seat_df.iterrows():
            seats.append({
                "name": str(r.get("short_party_name") or r.get("long_party_name") or ""),
                "long": _f(r.get("long_open_interest"), 0), "long_chg": _f(r.get("long_open_interest_chg"), 0),
                "short": _f(r.get("short_open_interest"), 0), "short_chg": _f(r.get("short_open_interest_chg"), 0),
            })

        varieties.append({
            "code": code, "name": name, "contract": str(main_key),
            "long": long_total, "short": short_total, "net_short": net_short,
            "long_chg": long_chg, "short_chg": short_chg, "net_short_chg": net_short_chg,
            "seats": seats,
        })

    return {"date": date, "varieties": varieties}


def _basis_build() -> dict:
    items, history = [], {}
    for code, name, idx_code in VARIETIES:
        fut = F.fetch_futures_main(code)
        spot = F.fetch_index_kline(idx_code, 150)
        if fut is None or fut.empty or spot is None or spot.empty:
            continue
        fdf = fut.copy()
        fdf["date"] = pd.to_datetime(fdf["date"], errors="coerce")
        fdf = fdf.dropna(subset=["date"]).set_index("date")["close"]
        sdf = spot.copy()
        sdf["date"] = pd.to_datetime(sdf["date"], errors="coerce")
        sdf = sdf.dropna(subset=["date"]).set_index("date")["close"]
        joined = pd.concat([fdf.rename("fut"), sdf.rename("spot")], axis=1).dropna()
        if joined.empty:
            continue
        joined["basis"] = joined["fut"] - joined["spot"]
        joined["rate"] = joined["basis"] / joined["spot"] * 100
        last = joined.iloc[-1]
        items.append({
            "code": code, "name": name, "date": _dstr(joined.index[-1]),
            "futures": _f(last["fut"], 1), "spot": _f(last["spot"], 1),
            "basis": _f(last["basis"], 1), "basis_rate": _f(last["rate"], 2),
        })
        tail = joined.tail(60)
        history[code] = _spark(tail["rate"].values, [str(i) for i in tail.index], n=60)
    if not items:
        raise RuntimeError("基差数据获取失败")
    return {"updated": _now_str(), "items": items, "history": history}


def futures(force: bool = False) -> dict:
    out: dict = {"updated": _now_str()}
    try:
        out["positions"] = _memo("futures_positions", 600, _positions_build, force=force)
    except Exception as e:  # noqa: BLE001
        out["positions"] = None
        out["positions_error"] = f"{type(e).__name__}: {e}"
    try:
        out["basis"] = _memo("futures_basis", 600, _basis_build, force=force)
    except Exception as e:  # noqa: BLE001
        out["basis"] = None
        out["basis_error"] = f"{type(e).__name__}: {e}"
    return out


# ================================================================ 4. 资金面（两融/ETF/北向）
def _margin_build() -> dict:
    dates = _trade_dates_back(40)
    start, end = dates[-1], dates[0]
    sse = F.fetch_margin_sse(start, end)
    if sse is None or sse.empty:
        raise RuntimeError("上交所两融数据为空")
    sse = sse.copy()
    sse["d"] = pd.to_datetime(sse["信用交易日期"], errors="coerce")
    sse = sse.dropna(subset=["d"]).sort_values("d")
    hist = [
        {"d": _dstr(r["d"])[5:], "balance": _f(r["融资余额"] / 1e8, 0), "buy": _f(r["融资买入额"] / 1e8, 0)}
        for _, r in sse.tail(30).iterrows()
    ]

    szse_latest = None
    for d in _trade_dates_back(4):
        try:
            z = F.fetch_margin_szse(d)
            if z is not None and not z.empty:
                szse_latest = {"date": d, "balance": _f(z.iloc[0].get("融资余额"), 0), "total": _f(z.iloc[0].get("融资融券余额"), 0)}
                break
        except Exception:  # noqa: BLE001
            continue

    sse_last = sse.iloc[-1]
    sse_bal = _f(sse_last["融资余额"] / 1e8, 0)
    total = None
    if szse_latest and szse_latest.get("balance") is not None and sse_bal is not None:
        total = _f(sse_bal + szse_latest["balance"], 0)

    return {
        "date": _dstr(sse_last["d"]),
        "sse_balance": sse_bal,
        "sse_buy": _f(sse_last["融资买入额"] / 1e8, 0),
        "szse": szse_latest,
        "total_balance": total,
        "history": hist,
    }


ETF_WATCH = [
    ("510300", "沪深300ETF"), ("510310", "沪深300ETF易方达"), ("159919", "沪深300ETF嘉实"),
    ("510050", "上证50ETF"), ("510500", "中证500ETF"), ("512100", "中证1000ETF"),
    ("588000", "科创50ETF"), ("159915", "创业板ETF"),
]


def _etf_shares_append(date: str, code: str, shares: float) -> None:
    store = _disk_load("etf_shares_history", ttl_hours=None) or {"shares": {}}
    shares_map = store.setdefault("shares", {})
    per = shares_map.setdefault(code, {})
    per[date] = shares
    _disk_save("etf_shares_history", store)


def _etf_build() -> dict:
    df = F.fetch_etf_spot()
    if df is None or df.empty:
        raise RuntimeError("ETF 实时行情为空")
    df = df.copy()
    df["_code"] = df["代码"].astype(str).str.zfill(6)
    date = _dstr(df["数据日期"].iloc[0]) if "数据日期" in df.columns else cn_today_str()

    store = _disk_load("etf_shares_history", ttl_hours=None) or {"shares": {}}
    shares_map = store.get("shares", {})

    items = []
    for code, alias in ETF_WATCH:
        row = df[df["_code"] == code]
        if row.empty:
            continue
        r = row.iloc[0]
        shares = _f(r.get("最新份额"))
        if shares and date:
            _etf_shares_append(date, code, shares)
        per = shares_map.get(code, {})
        per_dates = sorted(per.keys())
        chg, chg_days, chg5, chg20 = None, None, None, None
        if per_dates and shares:
            first_d = per_dates[0]
            chg = _f((shares - per[first_d]) / 1e8, 2)
            chg_days = len(per_dates)
            try:
                today_ts = pd.Timestamp(date)
                for nd, key in ((5, "chg5"), (20, "chg20")):
                    cand = [d for d in per_dates if (today_ts - pd.Timestamp(d)).days >= nd]
                    if cand:
                        base = per[max(cand)]
                        val = _f((shares - base) / 1e8, 2)
                        if nd == 5:
                            chg5 = val
                        else:
                            chg20 = val
            except Exception:  # noqa: BLE001
                pass
        items.append({
            "code": code, "name": str(r.get("名称") or alias),
            "price": _f(r.get("最新价"), 3), "pct": _f(r.get("涨跌幅"), 2),
            "shares": _f(shares / 1e8, 2) if shares else None,  # 亿份
            "chg": chg, "chg_days": chg_days, "chg5": chg5, "chg20": chg20,
            "amount": _f(r.get("成交额") / 1e8, 2) if _f(r.get("成交额")) else None,
            "discount": _f(r.get("基金折价率"), 2),
        })
    return {"date": date, "updated": _now_str(), "items": items,
            "history_days": max((len(v) for v in shares_map.values()), default=0)}


def _northbound_build() -> dict:
    summary = None
    try:
        s = F.fetch_hsgt_summary()
        if s is not None and not s.empty:
            summary = [
                {
                    "board": str(r.get("板块")), "dir": str(r.get("资金方向")),
                    "net_buy": _f(r.get("成交净买额"), 2),
                    "up": _f(r.get("上涨数"), 0), "down": _f(r.get("下跌数"), 0), "flat": _f(r.get("持平数"), 0),
                    "index": str(r.get("相关指数")), "index_pct": _f(r.get("指数涨跌幅"), 2),
                }
                for _, r in s.iterrows()
            ]
    except Exception:  # noqa: BLE001
        pass

    hist = None
    try:
        h = F.fetch_hsgt_hist()
        if h is not None and not h.empty:
            h = h.copy()
            h["_net"] = pd.to_numeric(h["当日成交净买额"], errors="coerce")
            hh = h.dropna(subset=["_net"]).tail(120)
            hist = _spark(hh["_net"].values, [str(x) for x in hh["日期"].values], n=120)
    except Exception:  # noqa: BLE001
        pass

    return {"updated": _now_str(), "summary": summary, "hist": hist,
            "note": "2024-08 起北向净买入不再实时披露，净买额为 0 属正常；历史曲线为停披前数据"}


def funds(force: bool = False) -> dict:
    out: dict = {"updated": _now_str()}
    for key, ttl, fn in (
        ("margin", 900, _margin_build),
        ("etf", 900, _etf_build),
        ("northbound", 900, _northbound_build),
    ):
        try:
            out[key] = _memo(f"funds_{key}", ttl, fn, force=force)
        except Exception as e:  # noqa: BLE001
            out[key] = None
            out[f"{key}_error"] = f"{type(e).__name__}: {e}"
    return out


# ================================================================ 5. 期权（IV + PCR）
# 每个标的给出候选 QVIX 源（不同源新鲜度不同），择优取「最后一个非零日」最新的
_QVIX_CANDIDATES = [
    ("50", "上证50", ["index_option_50etf_qvix", "index_option_50index_qvix"]),
    ("300", "沪深300", ["index_option_300etf_qvix", "index_option_300index_qvix"]),
    ("500", "中证500", ["index_option_500etf_qvix"]),
    ("1000", "中证1000", ["index_option_1000index_qvix"]),
    ("cyb", "创业板", ["index_option_cyb_qvix"]),
    ("kcb", "科创50", ["index_option_kcb_qvix"]),
]


def _qvix_clean(df: pd.DataFrame) -> pd.DataFrame:
    """清洗 QVIX：去空值/零值/异常值（出现过 106 这种脏数据），按日期升序。"""
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df = df.dropna(subset=["date", "close"])
    df = df[(df["close"] > 0) & (df["close"] < 200)]
    return df.sort_values("date")


def _iv_build() -> dict:
    items, errors = [], []
    for key, name, candidates in _QVIX_CANDIDATES:
        best = None
        for fn_name in candidates:
            try:
                df = _qvix_clean(F.fetch_qvix_func(fn_name))
                if df.empty:
                    continue
                if best is None or df["date"].iloc[-1] > best["date"].iloc[-1]:
                    best = df
            except Exception:  # noqa: BLE001
                continue
        if best is None or len(best) < 2:
            errors.append(key)
            continue
        closes = best["close"]
        value, prev = float(closes.iloc[-1]), float(closes.iloc[-2])
        items.append({
            "key": key, "name": name, "value": _f(value, 2), "prev": _f(prev, 2),
            "pct": _f((value / prev - 1) * 100, 2) if prev else None,
            "date": _dstr(best["date"].iloc[-1]),
            "spark": _spark(closes.values, [str(x) for x in best["date"].values], n=60),
        })
    return {"updated": _now_str(), "items": items, "errors": errors}


def _pcr_build() -> dict:
    now = datetime.now()
    end_months = [f"{now:%y%m}", f"{(now + timedelta(days=32)):%y%m}"]
    items, errors = [], []
    for symbol, name in (
        ("沪深300股指期权", "沪深300"),
        ("上证50股指期权", "上证50"),
        ("中证1000股指期权", "中证1000"),
    ):
        df = None
        for em in end_months:
            try:
                cand = F.fetch_option_board(symbol, em)
                if cand is not None and not cand.empty:
                    df = cand
                    break
            except Exception:  # noqa: BLE001
                continue
        if df is None or df.empty:
            errors.append(name)
            continue
        inst = df["instrument"].astype(str)
        call = df[inst.str.contains("-C-")]
        put = df[inst.str.contains("-P-")]
        c_vol, p_vol = _f(pd.to_numeric(call["volume"], errors="coerce").sum(), 0), _f(pd.to_numeric(put["volume"], errors="coerce").sum(), 0)
        c_pos, p_pos = _f(pd.to_numeric(call["position"], errors="coerce").sum(), 0), _f(pd.to_numeric(put["position"], errors="coerce").sum(), 0)
        items.append({
            "name": name,
            "call_vol": c_vol, "put_vol": p_vol,
            "vol_pcr": _f(p_vol / c_vol, 2) if c_vol else None,
            "call_oi": c_pos, "put_oi": p_pos,
            "oi_pcr": _f(p_pos / c_pos, 2) if c_pos else None,
        })
    return {"updated": _now_str(), "items": items, "errors": errors}


def options(force: bool = False) -> dict:
    out: dict = {"updated": _now_str()}
    try:
        out["iv"] = _memo("options_iv", 600, _iv_build, force=force)
    except Exception as e:  # noqa: BLE001
        out["iv"] = None
        out["iv_error"] = f"{type(e).__name__}: {e}"
    try:
        out["pcr"] = _memo("options_pcr", 300, _pcr_build, force=force)
    except Exception as e:  # noqa: BLE001
        out["pcr"] = None
        out["pcr_error"] = f"{type(e).__name__}: {e}"
    return out


# ================================================================ 6. 银行间利率
def _rates_build() -> dict:
    """回购定盘利率：repo_rate_hist（含 FDR=DR007定盘）优先，失败降级 repo_rate_query（仅 FR）。"""
    end = cn_today_str()
    start = (datetime.strptime(end, "%Y-%m-%d") - timedelta(days=45)).strftime("%Y-%m-%d")

    df = None
    source_note = None
    try:
        df = F.fetch_repo_rates(start, end)
    except Exception:  # noqa: BLE001
        try:
            df = F.fetch_repo_rate_query()
            source_note = "FDR(DR007定盘)源暂不可用，当前展示 FR 回购定盘利率"
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"回购定盘利率获取失败：{e}") from e
    if df is None or df.empty:
        raise RuntimeError("回购定盘利率为空")

    df = df.copy()
    df["_d"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["_d"]).sort_values("_d")

    def _col(name):
        return _num(df, name)

    items = []
    for key, name in (("FR007", "FR007"), ("FDR007", "DR007定盘(FDR007)"), ("FR001", "FR001"), ("FDR001", "FDR001")):
        s = _col(key).dropna()
        if s.empty:
            continue
        val = float(s.iloc[-1])
        prev = float(s.iloc[-2]) if len(s) >= 2 else None
        items.append({"key": key, "name": name, "value": _f(val, 3), "prev": _f(prev, 3) if prev else None,
                      "chg": _f(val - prev, 3) if prev is not None else None})
    hist = []
    for _, r in df.tail(30).iterrows():
        hist.append({"d": _dstr(r["_d"])[5:], "fr007": _f(r.get("FR007"), 3), "fdr007": _f(r.get("FDR007"), 3)})
    return {"updated": _now_str(), "date": _dstr(df["_d"].iloc[-1]), "items": items, "history": hist,
            "note": source_note}


def rates(force: bool = False) -> dict:
    return _memo("rates", 1800, _rates_build, force=force)


# ================================================================ 7. 宏观月度
def _month_str(x) -> str | None:
    s = str(x)
    try:
        if "年" in s:
            s2 = s.replace("年", "-").replace("月份", "").replace("月", "")
            y, m = s2.split("-")[:2]
            return f"{int(y):04d}-{int(m):02d}"
        if len(s) >= 6 and s[:6].isdigit():
            return f"{s[:4]}-{s[4:6]}"
    except Exception:  # noqa: BLE001
        return None
    return None


def _macro_monthly_build() -> dict:
    cached = _disk_load("macro_monthly", ttl_hours=12)
    if cached:
        return cached

    out: dict = {"updated": _now_str()}
    try:
        sz = F.fetch_shrzgm()
        if sz is not None and not sz.empty:
            sz = sz.copy()
            sz["_m"] = sz["月份"].map(_month_str)
            sz = sz.dropna(subset=["_m"]).sort_values("_m").tail(12)
            out["shrzgm"] = [{"month": r["_m"], "value": _f(r["社会融资规模增量"], 0)} for _, r in sz.iterrows()]
    except Exception as e:  # noqa: BLE001
        out["shrzgm"] = None
        out["shrzgm_error"] = f"{type(e).__name__}: {e}"
    try:
        ms = F.fetch_money_supply()
        if ms is not None and not ms.empty:
            ms = ms.copy()
            ms["_m"] = ms["月份"].map(_month_str)
            ms = ms.dropna(subset=["_m"]).sort_values("_m").tail(18)
            out["money"] = {
                "months": [r["_m"] for _, r in ms.iterrows()],
                "m1": [_f(r["货币(M1)-同比增长"], 1) for _, r in ms.iterrows()],
                "m2": [_f(r["货币和准货币(M2)-同比增长"], 1) for _, r in ms.iterrows()],
            }
    except Exception as e:  # noqa: BLE001
        out["money"] = None
        out["money_error"] = f"{type(e).__name__}: {e}"

    if out.get("shrzgm") or out.get("money"):
        _disk_save("macro_monthly", out)
    return out


def macro_monthly(force: bool = False) -> dict:
    if force:
        _MEMO.pop("macro_monthly", None)
    return _memo("macro_monthly", 3600, _macro_monthly_build, force=False)


# ================================================================ 8. 板块资金流
def _flows_build() -> dict:
    df = F.fetch_industry_flow()
    if df is None or df.empty:
        raise RuntimeError("行业资金流为空")
    items = []
    for _, r in df.iterrows():
        items.append({
            "name": str(r.get("行业")), "pct": _f(r.get("行业-涨跌幅"), 2),
            "net": _f(r.get("净额"), 2), "inflow": _f(r.get("流入资金"), 2), "outflow": _f(r.get("流出资金"), 2),
            "count": _f(r.get("公司家数"), 0), "leader": str(r.get("领涨股")), "leader_pct": _f(r.get("领涨股-涨跌幅"), 2),
        })
    items = [i for i in items if i["net"] is not None]
    items.sort(key=lambda x: x["net"], reverse=True)
    return {"updated": _now_str(), "items": items}


def flows(force: bool = False) -> dict:
    return _memo("flows", 300, _flows_build, force=force)


# ================================================================ 9. 产业资本（回购/增减持）
def _repurchase_rows(days: int = 45) -> dict | None:
    df = F.fetch_repurchase()
    if df is None or df.empty:
        return None
    df = df.copy()
    df["_d"] = pd.to_datetime(df["最新公告日期"], errors="coerce")
    cutoff = pd.Timestamp.now() - pd.Timedelta(days=days)
    recent = df[df["_d"] >= cutoff]
    if recent.empty:
        return {"count": 0, "amount": 0.0, "rows": []}
    recent = recent.copy()
    recent["_amt"] = pd.to_numeric(recent["已回购金额"], errors="coerce").fillna(0)
    total = _f(recent["_amt"].sum() / 1e8, 2)
    rows = []
    for _, r in recent.sort_values("_amt", ascending=False).head(10).iterrows():
        rows.append({
            "code": str(r.get("股票代码")), "name": str(r.get("股票简称")),
            "amount": _f(r.get("_amt") / 1e8, 2), "progress": str(r.get("实施进度")),
            "date": _dstr(r.get("_d")),
        })
    return {"count": int(len(recent)), "amount": total, "rows": rows}


def _ggcg_rows(days: int = 45) -> dict | None:
    df = F.fetch_ggcg()
    if df is None or df.empty:
        return None
    df = df.copy()
    df["_d"] = pd.to_datetime(df["公告日"], errors="coerce")
    cutoff = pd.Timestamp.now() - pd.Timedelta(days=days)
    recent = df[df["_d"] >= cutoff].copy()
    if recent.empty:
        return {"count": 0, "increase": 0, "decrease": 0, "rows": []}
    dir_col = "持股变动信息-增减"
    inc = int((recent[dir_col].astype(str) == "增持").sum())
    dec = int((recent[dir_col].astype(str) == "减持").sum())
    recent = recent.sort_values("_d", ascending=False).head(15)
    rows = []
    for _, r in recent.iterrows():
        rows.append({
            "code": str(r.get("代码")), "name": str(r.get("名称")), "holder": str(r.get("股东名称")),
            "dir": str(r.get(dir_col)), "shares": _f(r.get("持股变动信息-变动数量"), 2),
            "ratio": _f(r.get("持股变动信息-占总股本比例"), 3), "date": _dstr(r.get("_d")),
        })
    return {"count": int(len(recent)), "increase": inc, "decrease": dec, "rows": rows}


def holders(full: bool = False, force: bool = False) -> dict:
    def _build():
        out: dict = {"updated": _now_str()}
        try:
            out["repurchase"] = _repurchase_rows()
        except Exception as e:  # noqa: BLE001
            out["repurchase"] = None
            out["repurchase_error"] = f"{type(e).__name__}: {e}"
        if full:
            try:
                out["ggcg"] = _ggcg_rows()
                if out.get("ggcg"):
                    _disk_save("ggcg_recent", out["ggcg"])
            except Exception as e:  # noqa: BLE001
                out["ggcg"] = None
                out["ggcg_error"] = f"{type(e).__name__}: {e}"
        else:
            out["ggcg"] = _disk_load("ggcg_recent", ttl_hours=24)
            if out["ggcg"] is None:
                out["ggcg_hint"] = "股东增减持明细需点「加载增减持」按钮拉取（首次约 30~60s）"
        return out

    key = "holders_full" if full else "holders"
    return _memo(key, 3600, _build, force=force)


# ================================================================ 10. 指数估值
_VAL_CODES = [("000300", "沪深300"), ("000905", "中证500"), ("000852", "中证1000"), ("000016", "上证50")]


def _valuation_build() -> dict:
    cached = _disk_load("valuation", ttl_hours=12)
    if cached:
        return cached
    items, errors = [], []
    hist = None
    for code, name in _VAL_CODES:
        try:
            df = F.fetch_index_valuation(code)
            if df is None or df.empty:
                raise ValueError("empty")
            df = df.copy()
            df["_d"] = pd.to_datetime(df["日期"], errors="coerce")
            df = df.dropna(subset=["_d"]).sort_values("_d")
            last = df.iloc[-1]
            items.append({
                "code": code, "name": name, "date": _dstr(last["_d"]),
                "pe1": _f(last.get("市盈率1"), 2), "pe2": _f(last.get("市盈率2"), 2),
                "dy1": _f(last.get("股息率1"), 2), "dy2": _f(last.get("股息率2"), 2),
            })
            if code == "000300":
                hist = _spark(pd.to_numeric(df["市盈率1"], errors="coerce").values, [str(x) for x in df["_d"].values], n=30)
        except Exception:  # noqa: BLE001
            errors.append(code)
    out = {"updated": _now_str(), "items": items, "errors": errors, "hist": hist}
    if items:
        _disk_save("valuation", out)
    return out


def valuation(force: bool = False) -> dict:
    if force:
        _MEMO.pop("valuation", None)
    return _memo("valuation", 3600, _valuation_build, force=False)


# ================================================================ 汇总
SECTIONS = {
    "overseas": lambda force: overseas(force),
    "cn_market": lambda force: cn_market(force),
    "futures": lambda force: futures(force),
    "funds": lambda force: funds(force),
    "options": lambda force: options(force),
    "rates": lambda force: rates(force),
    "macro_monthly": lambda force: macro_monthly(force),
    "flows": lambda force: flows(force),
    "holders": lambda force: holders(full=False, force=force),
    "valuation": lambda force: valuation(force),
}


def dashboard(force: bool = False) -> dict:
    """一次性汇总所有 section（前端正常按 section 分别加载，此接口供调试/集成）。"""
    out: dict = {"updated": _now_str()}
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {name: ex.submit(fn, force) for name, fn in SECTIONS.items()}
        for name, fu in futs.items():
            try:
                out[name] = fu.result(timeout=180)
            except Exception as e:  # noqa: BLE001
                out[name] = {"error": f"{type(e).__name__}: {e}"}
    return out
