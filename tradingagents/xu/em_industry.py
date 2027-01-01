# -*- coding: utf-8 -*-
"""东财二级行业分类 + 行业精选池（市值前20 ∪ 成交量前20，沪深主板）。

数据源：
- 行情/市值/成交量：腾讯 qt.gtimg.cn（批量，字段 44/45 为流通/总市值，6 为成交量）
- 行业分类：东财 F10 `RPT_F10_BASIC_ORGINFO.BOARD_NAME_LEVEL`（一级-二级-三级，取中段）
- 交易板块：`TRADE_MARKETT`（上交所主板 / 深交所主板；剔除科创、创业板、北交所、风险警示板）
快照落盘：`<cache>/em_industry_universe.json`（脚本 `scripts/build_em_industry_universe.py` 可重建）。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pandas as pd
import requests

from .datasource import to_tencent_symbol

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
TENCENT_URL = "https://qt.gtimg.cn/q="
DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
SNAPSHOT_NAME = "em_industry_universe.json"
MAIN_BOARD_MARKETS = ("上交所主板", "深交所主板")
DEFAULT_TOP_N = 20

_SESSION = requests.Session()
_SESSION.headers.update({"User-Agent": UA})


def is_main_board_stock(code: str, market: str | None) -> bool:
    """识别沪深主板股票，包括仍属于主板的风险警示股票。"""
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
        return False
    return (
        (market in ("上交所主板", "上交所风险警示板") and code.startswith("60"))
        or (market in ("深交所主板", "深交所风险警示板") and code.startswith("00"))
    )


def _get_json(url: str, params: dict, retries: int = 3, timeout: int = 20):
    last = None
    for i in range(retries):
        try:
            r = _SESSION.get(url, params=params, timeout=timeout,
                             headers={"Referer": "https://data.eastmoney.com/"})
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.0 + i)
    raise RuntimeError(f"请求失败: {url} -> {last}")


def fetch_quotes_full(codes: list[str]) -> dict:
    return _fetch_quotes_full(codes)


def _fetch_quotes_full(codes: list[str]) -> dict:
    """腾讯批量行情：返回 {code: {name, price, pct, volume, amount_wan, turnover, mktcap, time}}。"""
    out: dict[str, dict] = {}
    symbols = [to_tencent_symbol(c) for c in codes]
    for i in range(0, len(symbols), 60):
        part = symbols[i : i + 60]
        txt = ""
        for attempt in range(3):
            try:
                r = _SESSION.get(TENCENT_URL + ",".join(part), timeout=15,
                                 headers={"Referer": "https://finance.qq.com"})
                txt = r.content.decode("gbk", "ignore")
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.8 + attempt)
        for line in txt.strip().split(";"):
            if '="' not in line:
                continue
            var = line.split("=")[0].strip()
            f = line.split('="')[1].rstrip('"').split("~")
            if len(f) < 46:
                continue
            try:
                out[str(f[2] or var[2:]).zfill(6)] = {
                    "name": f[1].strip(),
                    "price": float(f[3] or 0),
                    "open": float(f[5] or 0),
                    "high": float(f[33] or 0),
                    "low": float(f[34] or 0),
                    "pct": float(f[32] or 0),
                    "volume": float(f[6] or 0),
                    "amount_wan": float(f[37] or 0) if f[37] else 0.0,
                    "turnover": float(f[38] or 0) if f[38] else 0.0,
                    "mktcap": float(f[45] or 0),
                    "time": f[30],
                }
            except Exception:  # noqa: BLE001
                continue
        time.sleep(0.05)
    return out


def _fetch_em_orginfo() -> dict:
    """东财 F10 行业分类（全部 A 股交易板块，约 18 页）。返回 {code: {industry, market, name}}。"""
    out: dict[str, dict] = {}
    pn = 1
    while True:
        params = {
            "reportName": "RPT_F10_BASIC_ORGINFO",
            "columns": "SECURITY_CODE,SECURITY_NAME_ABBR,BOARD_NAME_LEVEL,TRADE_MARKETT",
            "pageSize": 500,
            "pageNumber": pn,
            "filter": ('(TRADE_MARKETT in ("上交所主板","深交所主板","深交所创业板","上交所科创板",'
                       '"北京证券交易所","深交所风险警示板","上交所风险警示板"))'),
        }
        d = _get_json(DATACENTER_URL, params)
        result = d.get("result") or {}
        data = result.get("data") or []
        if not data:
            break
        for row in data:
            code = str(row.get("SECURITY_CODE") or "").zfill(6)
            level = row.get("BOARD_NAME_LEVEL") or ""
            parts = str(level).split("-")
            if code and len(parts) >= 2:
                out[code] = {"industry": parts[1].strip(), "market": row.get("TRADE_MARKETT"),
                             "name": str(row.get("SECURITY_NAME_ABBR") or "").strip()}
        pages = int(result.get("pages") or 1)
        if pn >= pages:
            break
        pn += 1
        time.sleep(0.8)
    return out


def build_snapshot(cache_dir: Path, top_n: int = DEFAULT_TOP_N) -> dict:
    """重建东财二级行业可交易股票快照（沪深主板，剔除 ST/停牌）。"""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    sw_fp = cache_dir / "sw_industry.json"
    codes: list[str] = []
    if sw_fp.exists():
        try:
            codes = list((json.loads(sw_fp.read_text(encoding="utf-8")).get("industries") or {}).keys())
        except Exception:  # noqa: BLE001
            codes = []
    if not codes:
        raise RuntimeError("缺少 sw_industry.json，无法确定全市场代码列表")

    quotes = _fetch_quotes_full(codes)
    org = _fetch_em_orginfo()

    all_industry = {
        code: {"industry": info["industry"], "name": info.get("name") or "",
               "market": info.get("market")}
        for code, info in org.items()
    }
    universe = []
    for code, info in org.items():
        if info.get("market") not in MAIN_BOARD_MARKETS:
            continue
        q = quotes.get(code)
        if not q:
            continue
        name = str(q.get("name") or "")
        if "ST" in name.upper() or "退" in name:
            continue
        if float(q.get("volume") or 0) <= 0:
            continue
        universe.append({
            "code": code,
            "name": name,
            "industry": info["industry"],
            "market": info["market"],
            "mktcap": round(float(q.get("mktcap") or 0), 2),
            "volume": float(q.get("volume") or 0),
            "amount_wan": round(float(q.get("amount_wan") or 0), 2),
            "turnover": float(q.get("turnover") or 0),
            "price": float(q.get("price") or 0),
            "open": float(q.get("open") or 0),
            "high": float(q.get("high") or 0),
            "low": float(q.get("low") or 0),
            "pct": float(q.get("pct") or 0),
        })
    universe.sort(key=lambda r: (-r["mktcap"], r["code"]))

    # 行情时间戳取众数日期（如 20261223161456 -> 2026-12-23）
    dates = [str(quotes[c].get("time") or "")[:8] for c in (u["code"] for u in universe)
             if quotes.get(c, {}).get("time")]
    date = ""
    if dates:
        d = max(set(dates), key=dates.count)
        if len(d) == 8:
            date = f"{d[:4]}-{d[4:6]}-{d[6:8]}"

    snapshot = {
        "date": date,
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": "腾讯行情 qt.gtimg.cn + 东财F10 RPT_F10_BASIC_ORGINFO",
        "criteria": {
            "markets": list(MAIN_BOARD_MARKETS),
            "exclude": ["科创板", "创业板", "北交所", "风险警示板(ST/*ST)", "停牌"],
            "top_n": top_n,
        },
        "count": len(universe),
        "universe": universe,
        "all_industry": all_industry,
    }
    (cache_dir / SNAPSHOT_NAME).write_text(
        json.dumps(snapshot, ensure_ascii=False), encoding="utf-8"
    )
    return snapshot


def sync_klines_from_snapshot(cache_dir: Path, snapshot: dict) -> dict:
    """用快照里的最新行情更新本地日K缓存的最后一根（当日）bar。

    这样板块概览/板块轮动可以用最新行情重算，而无需对每只股票重新请求 K 线接口。
    """
    kdir = Path(cache_dir) / "kline"
    quote_date = str(snapshot.get("date") or "")[:10]
    updated = appended = skipped = 0
    if not quote_date:
        return {"updated": 0, "appended": 0, "skipped": 0}
    for u in snapshot.get("universe") or []:
        code = u.get("code")
        if not code:
            continue
        sym = to_tencent_symbol(code)
        fp = kdir / f"{sym}_day.csv"
        if not fp.exists():
            skipped += 1
            continue
        try:
            df = pd.read_csv(fp)
            if df.empty or "date" not in df.columns:
                skipped += 1
                continue
            last = str(df["date"].iloc[-1])[:10]
            row = {
                "date": quote_date,
                "open": float(u.get("open") or 0),
                "close": float(u.get("price") or 0),
                "high": float(u.get("high") or 0),
                "low": float(u.get("low") or 0),
                "volume": float(u.get("volume") or 0),
            }
            if row["close"] <= 0 or row["volume"] <= 0:
                skipped += 1
                continue
            if last == quote_date:
                idx = df.index[-1]
                for k, v in row.items():
                    if k != "date":
                        df.loc[idx, k] = v
                updated += 1
            elif last < quote_date:
                df = pd.concat([df, pd.DataFrame([row])], ignore_index=True)
                appended += 1
            else:
                skipped += 1
                continue
            df.to_csv(fp, index=False)
        except Exception:  # noqa: BLE001
            skipped += 1
    return {"updated": updated, "appended": appended, "skipped": skipped}


def load_snapshot(cache_dir: Path, build_if_missing: bool = True) -> dict:
    cache_dir = Path(cache_dir)
    fp = cache_dir / SNAPSHOT_NAME
    if fp.exists():
        try:
            return json.loads(fp.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    if build_if_missing:
        return build_snapshot(cache_dir)
    return {"date": "", "updated": "", "count": 0, "universe": []}


def ranked_industries(universe: list[dict], top_n: int = DEFAULT_TOP_N) -> dict[str, dict]:
    """按行业分组并计算市值/成交量排名，返回 {industry: {members, stocks}}。"""
    df = pd.DataFrame(universe)
    if df.empty:
        return {}
    df["mktcap"] = df["mktcap"].astype(float)
    df["volume"] = df["volume"].astype(float)
    out: dict[str, dict] = {}
    for ind, g in df.groupby("industry"):
        g = g.copy()
        g["rank_cap"] = g["mktcap"].rank(ascending=False, method="min").astype(int)
        g["rank_vol"] = g["volume"].rank(ascending=False, method="min").astype(int)
        sel = g[(g["rank_cap"] <= top_n) | (g["rank_vol"] <= top_n)].copy()
        sel["reason"] = sel.apply(
            lambda r: f"市值+成交量前{top_n}" if (r["rank_cap"] <= top_n and r["rank_vol"] <= top_n)
            else (f"市值前{top_n}" if r["rank_cap"] <= top_n else f"成交量前{top_n}"),
            axis=1,
        )
        sel = sel.sort_values(["rank_cap", "rank_vol", "code"])
        stocks = [{
            "code": r["code"], "name": r["name"], "mktcap": round(float(r["mktcap"]), 2),
            "volume": float(r["volume"]), "amount_wan": round(float(r["amount_wan"]), 2),
            "turnover": round(float(r["turnover"]), 2), "price": round(float(r["price"]), 2),
            "pct": round(float(r["pct"]), 2),
            "rank_cap": int(r["rank_cap"]), "rank_vol": int(r["rank_vol"]),
            "reason": r["reason"],
        } for _, r in sel.iterrows()]
        out[str(ind)] = {"members": int(len(g)), "stocks": stocks}
    return out


def catalog(snapshot: dict, top_n: int = DEFAULT_TOP_N) -> dict:
    """行业列表（东财二级，仅含沪深主板可交易股票的行业）。"""
    ranked = ranked_industries(snapshot.get("universe") or [], top_n=top_n)
    cap_by_ind: dict[str, float] = {}
    universe = snapshot.get("universe") or []
    if universe:
        cap_df = pd.DataFrame(universe)
        if not cap_df.empty and {"industry", "mktcap"}.issubset(cap_df.columns):
            cap_df["mktcap"] = pd.to_numeric(cap_df["mktcap"], errors="coerce").fillna(0.0)
            cap_by_ind = cap_df.groupby("industry")["mktcap"].sum().to_dict()
    rows = [
        {
            "industry": ind, "members": v["members"], "selected": len(v["stocks"]),
            "mktcap": round(float(cap_by_ind.get(ind, 0) or 0), 2),
        }
        for ind, v in sorted(ranked.items(), key=lambda kv: -kv[1]["members"])
    ]
    return {
        "date": snapshot.get("date"), "updated": snapshot.get("updated"),
        "count": len(rows), "industries": rows,
        "criteria": snapshot.get("criteria"), "universe_count": snapshot.get("count", 0),
    }


def industry_stocks(snapshot: dict, industry: str, top_n: int = DEFAULT_TOP_N) -> dict:
    """某行业的精选股票（市值前 N ∪ 成交量前 N）。"""
    ranked = ranked_industries(snapshot.get("universe") or [], top_n=top_n)
    it = ranked.get(industry)
    if it is None:
        return {"industry": industry, "error": "未找到该行业", "stocks": []}
    return {
        "industry": industry, "members": it["members"], "count": len(it["stocks"]),
        "stocks": it["stocks"], "date": snapshot.get("date"),
        "updated": snapshot.get("updated"), "criteria": snapshot.get("criteria"),
    }


def industry_groups(snapshot: dict, top_n: int | None = None) -> dict[str, pd.DataFrame]:
    """板块概览用：{industry: DataFrame(code, name, mktcap)}（按市值降序，取前 top_n）。"""
    df = pd.DataFrame(snapshot.get("universe") or [])
    if df.empty:
        return {}
    df = df[["code", "name", "industry", "mktcap"]].copy()
    df["mktcap"] = df["mktcap"].astype(float)
    groups: dict[str, pd.DataFrame] = {}
    for ind, g in df.groupby("industry"):
        g = g.sort_values("mktcap", ascending=False)
        if top_n:
            g = g.head(top_n)
        groups[str(ind)] = g.reset_index(drop=True)
    return groups
