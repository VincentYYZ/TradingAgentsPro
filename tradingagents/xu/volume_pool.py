# -*- coding: utf-8 -*-
"""自选股池（成交量前20）：每日定时任务维护。

规则：每个东财二级行业，取「前一交易日」成交量前 20 的沪深主板可交易股票
（与大盘看板精选池同一口径：剔除科创/创业板/北交所/ST/停牌）。

定时：后端进程内置循环每天 08:00–20:00（Asia/Shanghai）每 10 分钟自动执行；
也可手动触发 `POST /v1/xu/volume-pool/refresh` 或运行 `scripts/xu_volume_pool_job.py`。

模型维护：任务完成后调用本地 8000 端口的 OpenAI 兼容模型（.env 的
TA_BASE_URL / TA_LLM_QUICK，默认 Local_model）生成当日自选股池维护说明，
记录到池子快照的 `llm` 字段（失败不影响池子更新）。
"""
from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
import copy
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from . import em_industry
from .datasource import cached_kline, to_tencent_symbol

POOL_NAME = "volume_top20_pool.json"
CN_TZ = ZoneInfo("Asia/Shanghai")
DEFAULT_TOP_N = 20


def _cache_dir() -> Path:
    env = os.getenv("XU_CACHE_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    return Path(__file__).resolve().parents[2] / "data_cache_xu"


def _now_cn() -> datetime:
    return datetime.now(CN_TZ)


def _prev_trade_date(run_date: str) -> str:
    from tradingagents.dataflows.trade_calendar import previous_cn_trading_day
    return previous_cn_trading_day(run_date)


def _bar_volume_on(df: pd.DataFrame | None, date_str: str) -> float | None:
    if df is None or not len(df):
        return None
    try:
        d = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
        hit = df[d == date_str]
        if not len(hit):
            return None
        return float(hit["volume"].iloc[-1])
    except Exception:  # noqa: BLE001
        return None


def _load_prev_day_volumes(cache: Path, codes: list[str], prev_date: str,
                           workers: int = 10) -> dict[str, float]:
    """读取各股票在 prev_date 的日 K 成交量（手）。

    缓存文件若已包含 prev_date 且 mtime 晚于 prev_date 15:05（收盘后），直接使用；
    否则重新拉取腾讯日 K 并回写缓存。
    """
    cache = Path(cache)
    kdir = cache / "kline"
    kdir.mkdir(parents=True, exist_ok=True)
    cutoff = datetime.strptime(prev_date + " 15:05:00", "%Y-%m-%d %H:%M:%S").timestamp()

    def one(code: str):
        sym = to_tencent_symbol(code)
        fp = kdir / f"{sym}_day.csv"
        df = None
        if fp.exists():
            try:
                if fp.stat().st_mtime >= cutoff:
                    df = pd.read_csv(fp, parse_dates=["date"])
                    if _bar_volume_on(df, prev_date) is None:
                        df = None
            except Exception:  # noqa: BLE001
                df = None
        if df is None:
            try:
                df = cached_kline(sym, "day", 320, kdir, cache_hours=0, force=True)
            except Exception:  # noqa: BLE001
                return code, None
        vol = _bar_volume_on(df, prev_date)
        return code, vol

    out: dict[str, float] = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(one, c) for c in codes]
        for fu in as_completed(futs):
            code, vol = fu.result()
            if vol is not None and vol > 0:
                out[code] = vol
    return out


def load_pool(cache_dir: Path | None = None) -> dict:
    cache = Path(cache_dir) if cache_dir else _cache_dir()
    fp = cache / POOL_NAME
    if not fp.exists():
        return {}
    try:
        return json.loads(fp.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _llm_config() -> tuple[str, str, str]:
    base = (os.getenv("TA_BASE_URL") or "http://127.0.0.1:8000/v1").rstrip("/")
    key = os.getenv("TA_API_KEY") or "dummy"
    model = os.getenv("TA_LLM_QUICK") or os.getenv("TA_LLM_DEEP") or "Local_model"
    return base, key, model


def llm_maintenance_note(pool: dict, prev: dict | None = None, timeout: int = 180) -> dict:
    """调用本地模型（8000 端口）生成自选股池维护说明。"""
    base, key, model = _llm_config()
    inds = pool.get("industries") or {}
    top_inds = sorted(
        ({"industry": ind, "stocks": len(v.get("stocks") or []),
          "volume": sum(float(s.get("volume") or 0) for s in (v.get("stocks") or []))}
         for ind, v in inds.items()),
        key=lambda x: -x["volume"],
    )[:8]
    all_stocks = []
    for ind, v in inds.items():
        for s in v.get("stocks") or []:
            all_stocks.append({**s, "industry": ind})
    top_stocks = sorted(all_stocks, key=lambda s: -float(s.get("volume") or 0))[:15]
    prev_codes = set(prev.get("codes") or []) if prev else set()
    cur_codes = set(pool.get("codes") or [])
    name_of = {s["code"]: s.get("name") for s in all_stocks}
    added = [name_of.get(c, c) for c in sorted(cur_codes - prev_codes)][:20]
    removed = [name_of.get(c, c) for c in sorted(prev_codes - cur_codes)][:20]

    lines = [
        f"数据日期：{pool.get('date')}（前一交易日收盘）",
        f"覆盖行业：{pool.get('count')} 个；池内去重股票：{pool.get('stock_count')} 只",
        "成交量最大的行业（前8）：" + "、".join(
            f"{x['industry']}({x['stocks']}只)" for x in top_inds),
        "成交量最大的个股（前15）：" + "、".join(
            f"{s.get('name')}[{s.get('industry')}]{int(s.get('volume') or 0)}手" for s in top_stocks),
    ]
    if prev and prev_codes:
        lines.append(f"相对上一期新进 {len(cur_codes - prev_codes)} 只：" + "、".join(added or ["无"]))
        lines.append(f"相对上一期退出 {len(prev_codes - cur_codes)} 只：" + "、".join(removed or ["无"]))
    prompt = "\n".join(lines)
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": (
                "你是A股自选股池维护助手。根据给定的当日成交量前20股票池数据，"
                "用简洁的中文（不超过200字、3-5句话）总结本次维护结果：数据日期、"
                "覆盖规模、最活跃的行业和个股、相对上一期的变化。不要给投资建议，"
                "不要输出 Markdown 标题或表格。")},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
        "max_tokens": 1500,
    }
    try:
        r = requests.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json=payload,
            timeout=(5, timeout),
        )
        r.raise_for_status()
        d = r.json()
        msg = ((d.get("choices") or [{}])[0].get("message") or {})
        text = (msg.get("content") or "").strip()
        if not text:
            text = (msg.get("reasoning_content") or "").strip()
        text = " ".join(text.split())[:500]
        return {
            "ok": bool(text), "model": model, "base_url": base,
            "summary": text or "模型返回为空",
            "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False, "model": model, "base_url": base,
            "summary": "", "error": str(e)[:300],
            "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        }


def run_daily_job(cache_dir: Path | None = None, top_n: int = DEFAULT_TOP_N,
                  use_llm: bool = True, refresh_snapshot: bool = True) -> dict:
    """执行一次自选股池维护（前一交易日成交量前 top_n / 每个东财二级行业）。"""
    cache = Path(cache_dir) if cache_dir else _cache_dir()
    cache.mkdir(parents=True, exist_ok=True)
    now = _now_cn()
    today = now.strftime("%Y-%m-%d")
    prev_date = _prev_trade_date(today)

    prev_pool = load_pool(cache)

    snap = em_industry.load_snapshot(cache, build_if_missing=True)
    if refresh_snapshot and (not snap.get("universe") or str(snap.get("date") or "") < prev_date):
        try:
            snap = em_industry.build_snapshot(cache, top_n=top_n)
        except Exception:  # noqa: BLE001
            snap = em_industry.load_snapshot(cache, build_if_missing=False)

    universe = snap.get("universe") or []
    universe_by_code = {u["code"]: u for u in universe}
    reuse = (
        prev_pool.get("date") == prev_date
        and prev_pool.get("top_n") == top_n
        and isinstance(prev_pool.get("industries"), dict)
        and bool(prev_pool.get("codes"))
    )
    if reuse:
        industries = copy.deepcopy(prev_pool["industries"])
        for item in industries.values():
            for stock in item.get("stocks") or []:
                u = universe_by_code.get(stock.get("code"))
                if not u:
                    continue
                stock.update({
                    "name": u.get("name") or stock.get("name"),
                    "market": u.get("market") or stock.get("market"),
                    "mktcap": round(float(u.get("mktcap") or 0), 2),
                    "amount_wan": round(float(u.get("amount_wan") or 0), 2),
                    "turnover": round(float(u.get("turnover") or 0), 2),
                    "price": round(float(u.get("price") or 0), 2),
                    "pct": round(float(u.get("pct") or 0), 2),
                })
    else:
        codes = [u["code"] for u in universe]
        vols = _load_prev_day_volumes(cache, codes, prev_date)

        df = pd.DataFrame(universe)
        if df.empty:
            raise RuntimeError("东财行业快照为空，无法构建自选股池")
        df["prev_volume"] = df["code"].map(vols)
        df = df[df["prev_volume"].notna() & (df["prev_volume"] > 0)].copy()

        industries: dict[str, dict] = {}
        for ind, g in df.groupby("industry"):
            g = g.copy()
            g["rank_vol"] = g["prev_volume"].rank(ascending=False, method="min").astype(int)
            g["rank_cap"] = g["mktcap"].rank(ascending=False, method="min").astype(int)
            sel = g.sort_values("prev_volume", ascending=False).head(top_n)
            stocks = [{
                "code": r["code"], "name": r["name"], "market": r["market"],
                "volume": float(r["prev_volume"]), "rank_vol": int(r["rank_vol"]),
                "rank_cap": int(r["rank_cap"]), "mktcap": round(float(r["mktcap"]), 2),
                "amount_wan": round(float(r["amount_wan"]), 2),
                "turnover": round(float(r["turnover"]), 2),
                "price": round(float(r["price"]), 2), "pct": round(float(r["pct"]), 2),
            } for _, r in sel.iterrows()]
            industries[str(ind)] = {"members": int(len(g)), "stocks": stocks}

    all_codes = sorted({s["code"] for v in industries.values() for s in v["stocks"]})
    same_selection = (
        prev_pool.get("date") == prev_date
        and list(prev_pool.get("codes") or []) == all_codes
    )
    previous_llm = prev_pool.get("llm") or {}
    preserve_llm = same_selection and bool(previous_llm.get("ok"))
    history = list(prev_pool.get("history") or [])[-29:]

    pool = {
        "date": prev_date,
        "updated": now.strftime("%Y-%m-%d %H:%M:%S"),
        "top_n": top_n,
        "criteria": {
            "markets": list(em_industry.MAIN_BOARD_MARKETS),
            "exclude": ["科创板", "创业板", "北交所", "风险警示板(ST/*ST)", "停牌"],
            "metric": "前一交易日成交量(手)前20/行业",
        },
        "count": len(industries),
        "stock_count": len(all_codes),
        "codes": all_codes,
        "industries": industries,
        "llm": previous_llm if preserve_llm else {"ok": False, "status": "pending"},
        "last_run_date": today,
        "last_attempt_status": "running",
    }
    fp = cache / POOL_NAME
    fp.write_text(json.dumps(pool, ensure_ascii=False), encoding="utf-8")

    if use_llm and not preserve_llm:
        pool["llm"] = llm_maintenance_note(pool, prev_pool)
    pool["last_attempt_status"] = "ok"
    if not same_selection or not history:
        history.append({
            "date": pool["date"], "run_date": today, "updated": pool["updated"],
            "count": pool["count"], "stock_count": pool["stock_count"],
            "llm_ok": bool((pool.get("llm") or {}).get("ok")),
        })
    pool["history"] = history
    fp.write_text(json.dumps(pool, ensure_ascii=False), encoding="utf-8")
    return pool


def pool_catalog(cache_dir: Path | None = None) -> dict:
    pool = load_pool(cache_dir)
    if not pool:
        return {"date": "", "updated": "", "count": 0, "stock_count": 0, "industries": [],
                "llm": {}, "top_n": DEFAULT_TOP_N}
    return {
        "date": pool.get("date"), "updated": pool.get("updated"),
        "count": pool.get("count"), "stock_count": pool.get("stock_count"),
        "top_n": pool.get("top_n"), "criteria": pool.get("criteria"),
        "llm": pool.get("llm") or {}, "history": pool.get("history") or [],
        "industries": [
            {"industry": ind, "members": v.get("members"), "count": len(v.get("stocks") or [])}
            for ind, v in sorted((pool.get("industries") or {}).items())
        ],
    }


def pool_industry_stocks(industry: str, cache_dir: Path | None = None) -> dict:
    pool = load_pool(cache_dir)
    ind = (pool.get("industries") or {}).get(industry)
    if not pool:
        return {"industry": industry, "date": "", "stocks": [], "error": "自选股池尚未生成（每天 08:00–20:00 每10分钟自动更新）"}
    if ind is None:
        return {"industry": industry, "date": pool.get("date"), "stocks": [], "error": "该行业暂无自选股池数据"}
    return {
        "industry": industry, "date": pool.get("date"), "updated": pool.get("updated"),
        "members": ind.get("members"), "count": len(ind.get("stocks") or []),
        "stocks": ind.get("stocks") or [], "llm": pool.get("llm") or {},
        "criteria": pool.get("criteria"),
    }
