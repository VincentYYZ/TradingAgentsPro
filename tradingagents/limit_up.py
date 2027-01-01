# -*- coding: utf-8 -*-
"""每日涨停统计：东财涨停/炸板/跌停/昨涨停四池 + 情绪指标，按交易日持久化。

数据源：push2ex.eastmoney.com（东财涨停板行情中心，四池）
存储：<repo>/data_cache_limit_up/daily/YYYY-MM-DD.json + history.json
定时：后端交易日 08:00–20:00（Asia/Shanghai）每 10 分钟自动统计当日并写入缓存；
      也可通过 POST /v1/limit-up/refresh 手动触发 / 回补历史。
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
ZTB_UT = "7eea3edcaed734bea9cbfc24409ed989"
CN_TZ = ZoneInfo("Asia/Shanghai")


def cache_dir() -> Path:
    env = os.getenv("LIMIT_UP_CACHE_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    return Path(__file__).resolve().parents[1] / "data_cache_limit_up"


def _daily_dir() -> Path:
    d = cache_dir() / "daily"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _fmt_zt_time(t) -> str:
    try:
        s = str(int(t)).zfill(6)
        return f"{s[0:2]}:{s[2:4]}:{s[4:6]}"
    except Exception:  # noqa: BLE001
        return ""


def _board(code: str) -> str:
    c = str(code or "").zfill(6)
    if c.startswith(("60", "00")):
        return "主板"
    if c.startswith("30"):
        return "创业板"
    if c.startswith("68"):
        return "科创板"
    if c.startswith(("8", "4", "92")):
        return "北交所"
    return "其他"


def _is_tradable(code: str) -> bool:
    """用户可交易范围：沪深主板（剔除科创/创业板/北交所）。"""
    return _board(code) == "主板"


def _fetch_pool(endpoint: str, sort: str, date: str, retries: int = 3) -> list[dict]:
    url = f"https://push2ex.eastmoney.com/{endpoint}"
    params = {"ut": ZTB_UT, "dpt": "wz.ztzt", "Pageindex": 0,
              "pagesize": 10000, "sort": sort, "date": date}
    headers = {"User-Agent": UA, "Referer": "https://quote.eastmoney.com/"}
    last = None
    for i in range(retries):
        try:
            r = requests.get(url, params=params, headers=headers, timeout=15)
            r.raise_for_status()
            return (r.json().get("data") or {}).get("pool") or []
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(0.8 + i * 0.8)
    raise RuntimeError(f"涨停板池 {endpoint} 请求失败: {last}")


def _parse_zt(pool: list[dict]) -> list[dict]:
    out = []
    for p in pool:
        code = str(p.get("c") or "").zfill(6)
        zttj = p.get("zttj") or {}
        out.append({
            "code": code, "name": p.get("n", ""), "board": _board(code),
            "tradable": _is_tradable(code),
            "price": round(float(p.get("p") or 0) / 1000, 2),
            "pct": round(float(p.get("zdp") or 0), 2),
            "amount": float(p.get("amount") or 0),
            "float_cap": float(p.get("ltsz") or 0),
            "turnover": round(float(p.get("hs") or 0), 2),
            "limit_days": int(p.get("lbc") or 0),
            "first_seal": _fmt_zt_time(p.get("fbt")),
            "last_seal": _fmt_zt_time(p.get("lbt")),
            "seal_fund": float(p.get("fund") or 0),
            "break_times": int(p.get("zbc") or 0),
            "industry": p.get("hybk", "") or "",
            "zt_stat": f"{zttj.get('days', '?')}天{zttj.get('ct', '?')}板",
        })
    return out


def _parse_zb(pool: list[dict]) -> list[dict]:
    out = []
    for p in pool:
        code = str(p.get("c") or "").zfill(6)
        zttj = p.get("zttj") or {}
        out.append({
            "code": code, "name": p.get("n", ""), "board": _board(code),
            "tradable": _is_tradable(code),
            "price": round(float(p.get("p") or 0) / 1000, 2),
            "limit_price": round(float(p.get("ztp") or 0) / 1000, 2),
            "pct": round(float(p.get("zdp") or 0), 2),
            "turnover": round(float(p.get("hs") or 0), 2),
            "first_seal": _fmt_zt_time(p.get("fbt")),
            "break_times": int(p.get("zbc") or 0),
            "amplitude": round(float(p.get("zf") or 0), 2),
            "speed": round(float(p.get("zs") or 0), 2),
            "industry": p.get("hybk", "") or "",
            "zt_stat": f"{zttj.get('days', '?')}天{zttj.get('ct', '?')}板",
        })
    return out


def _parse_dt(pool: list[dict]) -> list[dict]:
    out = []
    for p in pool:
        code = str(p.get("c") or "").zfill(6)
        out.append({
            "code": code, "name": p.get("n", ""), "board": _board(code),
            "tradable": _is_tradable(code),
            "price": round(float(p.get("p") or 0) / 1000, 2),
            "pct": round(float(p.get("zdp") or 0), 2),
            "turnover": round(float(p.get("hs") or 0), 2),
            "pe": p.get("pe"),
            "seal_fund": float(p.get("fund") or 0),
            "last_seal": _fmt_zt_time(p.get("lbt")),
            "board_amount": p.get("fba"),
            "dt_days": int(p.get("days") or 0),
            "open_times": int(p.get("oc") or 0),
            "industry": p.get("hybk", "") or "",
        })
    return out


def _parse_yzt(pool: list[dict]) -> list[dict]:
    out = []
    for p in pool:
        code = str(p.get("c") or "").zfill(6)
        zttj = p.get("zttj") or {}
        out.append({
            "code": code, "name": p.get("n", ""), "board": _board(code),
            "tradable": _is_tradable(code),
            "price": round(float(p.get("p") or 0) / 1000, 2),
            "pct": round(float(p.get("zdp") or 0), 2),
            "turnover": round(float(p.get("hs") or 0), 2),
            "amplitude": round(float(p.get("zf") or 0), 2),
            "speed": round(float(p.get("zs") or 0), 2),
            "y_first_seal": _fmt_zt_time(p.get("yfbt")),
            "y_limit_days": int(p.get("ylbc") or 0),
            "industry": p.get("hybk", "") or "",
            "zt_stat": f"{zttj.get('days', '?')}天{zttj.get('ct', '?')}板",
        })
    return out


def _build_stats(zt: list[dict], zb: list[dict], dt: list[dict], yzt: list[dict]) -> dict:
    ladder: dict[str, int] = {}
    ladder_detail: dict[str, list[str]] = {}
    for s in zt:
        k = str(s.get("limit_days") or 0)
        ladder[k] = ladder.get(k, 0) + 1
        ladder_detail.setdefault(k, []).append(s.get("name") or s.get("code"))
    zt_codes = {s["code"] for s in zt}
    yzt_total = len(yzt)
    promoted = sum(1 for s in yzt if s["code"] in zt_codes)
    yzt_pcts = [s.get("pct") or 0 for s in yzt]
    ind: dict[str, dict] = {}
    for s in zt:
        k = s.get("industry") or "其他"
        it = ind.setdefault(k, {"industry": k, "count": 0, "seal_fund": 0.0, "stocks": []})
        it["count"] += 1
        it["seal_fund"] += float(s.get("seal_fund") or 0)
        it["stocks"].append(s.get("name") or s["code"])
    industry_dist = sorted(
        ({"industry": v["industry"], "count": v["count"],
          "seal_fund": round(v["seal_fund"], 2), "stocks": v["stocks"]}
         for v in ind.values()),
        key=lambda x: (-x["count"], -x["seal_fund"]),
    )
    return {
        "zt_count": len(zt),
        "zt_tradable_count": sum(1 for s in zt if s.get("tradable")),
        "zb_count": len(zb),
        "dt_count": len(dt),
        "break_rate": round(len(zb) / (len(zt) + len(zb)) * 100, 1) if (zt or zb) else 0.0,
        "max_height": max((s.get("limit_days") or 0 for s in zt), default=0),
        "ladder": {str(k): ladder[k] for k in sorted(ladder, key=lambda x: int(x))},
        "ladder_detail": {str(k): ladder_detail[k] for k in sorted(ladder_detail, key=lambda x: int(x))},
        "yzt_count": yzt_total,
        "promoted_count": promoted,
        "promotion_rate": round(promoted / yzt_total * 100, 1) if yzt_total else 0.0,
        "yzt_avg_pct": round(sum(yzt_pcts) / len(yzt_pcts), 2) if yzt_pcts else 0.0,
        "yzt_up_count": sum(1 for p in yzt_pcts if p > 0),
        "industry_dist": industry_dist,
    }


def _summary(snap: dict) -> dict:
    s = snap.get("stats") or {}
    return {
        "date": snap.get("date"),
        "updated": snap.get("updated"),
        "zt_count": s.get("zt_count", 0),
        "zt_tradable_count": s.get("zt_tradable_count", 0),
        "zb_count": s.get("zb_count", 0),
        "dt_count": s.get("dt_count", 0),
        "break_rate": s.get("break_rate", 0),
        "max_height": s.get("max_height", 0),
        "promotion_rate": s.get("promotion_rate", 0),
        "yzt_avg_pct": s.get("yzt_avg_pct", 0),
    }


def _load_history() -> list[dict]:
    fp = cache_dir() / "history.json"
    if not fp.exists():
        return []
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001
        return []


def _save_history(items: list[dict]) -> None:
    items = sorted(items, key=lambda x: str(x.get("date") or ""))
    fp = cache_dir() / "history.json"
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")


def refresh_day(date: str | None = None) -> dict:
    """抓取并存储某交易日（YYYY-MM-DD，默认最近交易日）的涨停统计。"""
    today = datetime.now(CN_TZ).strftime("%Y-%m-%d")
    if not date:
        from tradingagents.dataflows.trade_calendar import is_cn_trading_day, previous_cn_trading_day
        date = today if is_cn_trading_day(today) else previous_cn_trading_day(today)
    date = str(date)[:10]
    date_compact = date.replace("-", "")

    zt_raw = _fetch_pool("getTopicZTPool", "fbt:asc", date_compact)
    time.sleep(0.25)
    zb_raw = _fetch_pool("getTopicZBPool", "fbt:asc", date_compact)
    time.sleep(0.25)
    dt_raw = _fetch_pool("getTopicDTPool", "fund:asc", date_compact)
    time.sleep(0.25)
    yzt_raw = _fetch_pool("getYesterdayZTPool", "zs:desc", date_compact)

    if not zt_raw and not zb_raw and not dt_raw and not yzt_raw:
        raise RuntimeError(f"{date} 无涨停数据（可能非交易日或数据源暂不可用）")

    zt = [s for s in _parse_zt(zt_raw) if s.get("tradable")]
    zb = [s for s in _parse_zb(zb_raw) if s.get("tradable")]
    dt = [s for s in _parse_dt(dt_raw) if s.get("tradable")]
    yzt = [s for s in _parse_yzt(yzt_raw) if s.get("tradable")]
    stats = _build_stats(zt, zb, dt, yzt)
    snap = {
        "date": date,
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": "东财涨停板行情中心 push2ex（涨停/炸板/跌停/昨涨停四池，仅沪深主板）",
        "stats": stats,
        "zt_pool": zt,
        "zb_pool": zb,
        "dt_pool": dt,
        "yzt_pool": yzt,
    }
    fp = _daily_dir() / f"{date}.json"
    fp.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")

    hist = [h for h in _load_history() if h.get("date") != date]
    hist.append(_summary(snap))
    _save_history(hist)
    return snap


def list_dates() -> list[str]:
    files = sorted(p.stem for p in _daily_dir().glob("*.json"))
    return files


def get_day(date: str | None = None) -> dict | None:
    if not date:
        dates = list_dates()
        if not dates:
            return None
        date = dates[-1]
    fp = _daily_dir() / f"{date}.json"
    if not fp.exists():
        return None
    try:
        return json.loads(fp.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def history(days: int = 60) -> list[dict]:
    items = _load_history()
    items.sort(key=lambda x: str(x.get("date") or ""))
    if days and days > 0:
        items = items[-days:]
    return items


def overview(date: str | None = None) -> dict:
    """页面主接口：某日完整统计 + 历史摘要 + 可选日期列表。"""
    dates = list_dates()
    snap = get_day(date)
    if snap is None and dates:
        snap = get_day(dates[-1])
    if snap is None:
        return {
            "date": date or "", "updated": "", "stats": {}, "zt_pool": [], "zb_pool": [],
            "dt_pool": [], "yzt_pool": [], "history": history(120), "dates": dates,
            "error": "暂无涨停统计数据（交易日 08:00–20:00 每 10 分钟自动统计，或点击刷新）",
        }
    return {
        **snap,
        "history": history(120),
        "dates": dates,
    }



def _range_date(value: str | None, label: str) -> str | None:
    if value is None or not str(value).strip():
        return None
    text = str(value).strip()
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        raise ValueError(f"{label}格式不正确，应为 YYYY-MM-DD") from None
    if parsed.strftime("%Y-%m-%d") != text:
        raise ValueError(f"{label}格式不正确，应为 YYYY-MM-DD")
    return text


def _industry_breakdown(pool: list[dict]) -> list[dict]:
    groups: dict[str, dict] = {}
    for stock in pool:
        if not isinstance(stock, dict):
            continue
        industry = str(stock.get("industry") or "").strip() or "其他"
        item = groups.setdefault(industry, {"industry": industry, "count": 0, "stocks": []})
        item["count"] += 1
        item["stocks"].append(stock.get("name") or stock.get("code") or "")
    return sorted(groups.values(), key=lambda item: (-item["count"], item["industry"]))


def range_overview(start: str | None = None, end: str | None = None) -> dict:
    """所选日期区间内每个已缓存交易日的涨停/跌停股票、数量和行业分布。"""
    dates = list_dates()
    start = _range_date(start, "开始日期")
    end = _range_date(end, "结束日期")
    if not dates:
        return {"start": start or "", "end": end or "", "days": [], "dates": [], "count": 0,
                "error": "暂无涨停统计缓存"}
    start = start or dates[0]
    end = end or dates[-1]
    if start > end:
        raise ValueError("开始日期不能晚于结束日期")
    days = []
    for date in dates:
        if not (start <= date <= end):
            continue
        snap = get_day(date)
        if not isinstance(snap, dict):
            continue
        zt_pool = snap.get("zt_pool") or []
        dt_pool = snap.get("dt_pool") or []
        stats = snap.get("stats") or {}
        days.append({
            "date": snap.get("date") or date,
            "updated": snap.get("updated"),
            "zt_count": len(zt_pool),
            "dt_count": len(dt_pool),
            "zt_pool": zt_pool,
            "dt_pool": dt_pool,
            "zt_industries": _industry_breakdown(zt_pool),
            "dt_industries": _industry_breakdown(dt_pool),
            "max_height": stats.get("max_height", 0),
        })
    return {"start": start, "end": end, "days": days, "dates": dates, "count": len(days)}

def status() -> dict:
    dates = list_dates()
    fp = cache_dir() / "status.json"
    st = {}
    if fp.exists():
        try:
            st = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            st = {}
    return {
        "latest_date": dates[-1] if dates else "",
        "dates_count": len(dates),
        "last_run": st,
        "cache_dir": str(cache_dir()),
    }


def get_kline(code: str, days: int = 30) -> dict:
    """个股最近 days 个交易日的日线（腾讯日K，缓存于 data_cache_xu/kline）。"""
    from tradingagents.xu.datasource import cached_kline, to_tencent_symbol

    code = str(code).strip().zfill(6)
    days = max(5, min(int(days or 30), 120))
    cache = Path(__file__).resolve().parents[1] / "data_cache_xu" / "kline"
    cache.mkdir(parents=True, exist_ok=True)
    sym = to_tencent_symbol(code)
    df = cached_kline(sym, "day", max(days + 20, 80), cache, cache_hours=6.0)
    if df is None or df.empty:
        return {"code": code, "days": days, "candles": []}
    tail = df.tail(days)
    candles = [{
        "date": str(d)[:10],
        "open": round(float(o), 2), "high": round(float(h), 2),
        "low": round(float(l), 2), "close": round(float(c), 2),
        "volume": float(v),
    } for d, o, h, l, c, v in zip(tail["date"], tail["open"], tail["high"], tail["low"], tail["close"], tail["volume"])]
    return {"code": code, "days": days, "candles": candles}
