# -*- coding: utf-8 -*-
"""宏观数据采集层：海外（yfinance）+ 国内（akshare / 腾讯直连）。

设计要点：
- 所有上游调用集中在此，统一重试（网络抖动：sina SSL / yahoo TLS 均出现过）；
- akshare 调用加信号量，避免与主分析链（cn_akshare provider）并发抢占数据源；
- 只返回原始 DataFrame/dict，不做展示层加工（展示加工在 service.py）。
"""
from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import requests

from tradingagents.xu import datasource as xu_ds

_AK_SEM = threading.Semaphore(3)
_AK_MODULE = None
_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"


def _ak():
    global _AK_MODULE
    if _AK_MODULE is None:
        import akshare as ak  # type: ignore

        _AK_MODULE = ak
    return _AK_MODULE


def _retry(fn, attempts: int = 3, delay: float = 0.8):
    last = None
    for i in range(attempts):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(delay * (i + 1))
    raise last  # type: ignore[misc]


# ---------------------------------------------------------------- 海外（yfinance）
def fetch_yf_history(symbol: str, days: int = 120) -> pd.DataFrame:
    """单标的日线（yfinance）。注意：批量 yf.download 在本机会触发 TLS 报错，故逐个拉取。"""

    def _do():
        import yfinance as yf  # type: ignore

        df = yf.Ticker(symbol).history(period=f"{days}d", interval="1d", auto_adjust=False)
        if df is None or df.empty:
            raise ValueError(f"empty history for {symbol}")
        return df

    return _retry(_do, attempts=3, delay=1.2)


def fetch_overseas_all(symbols: list[str], days: int = 120, workers: int = 4) -> dict[str, pd.DataFrame | None]:
    """并发拉取一组海外标的日线。失败的标的返回 None（不抛异常）。"""
    out: dict[str, pd.DataFrame | None] = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fetch_yf_history, s, days): s for s in symbols}
        for fu in as_completed(futs):
            s = futs[fu]
            try:
                out[s] = fu.result()
            except Exception:  # noqa: BLE001
                out[s] = None
    return out


def fetch_sina_hf_kline(symbol: str = "CHA50CFD") -> pd.DataFrame:
    """新浪外盘期货日线（默认富时A50期货 CHA50CFD）。返回 date/open/high/low/close/volume。"""
    url = (
        "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20t=/"
        f"GlobalFuturesService.getGlobalFuturesDailyKLine?symbol={symbol}"
    )

    def _do():
        r = requests.get(url, headers={"User-Agent": _UA, "Referer": "https://finance.sina.com.cn"}, timeout=15)
        r.raise_for_status()
        m = re.search(r"\((\[.*\])\)", r.text.replace("\n", ""))
        if not m:
            raise ValueError("sina hf kline parse failed")
        rows = json.loads(m.group(1))
        df = pd.DataFrame(
            [{"date": it["date"], "open": float(it["open"]), "high": float(it["high"]),
              "low": float(it["low"]), "close": float(it["close"]), "volume": float(it.get("volume") or 0)}
             for it in rows]
        )
        return df

    return _retry(_do, attempts=2, delay=1.0)


def fetch_forex_hist(code: str = "USDCNH") -> pd.DataFrame:
    """东财外汇日线（默认美元兑离岸人民币）。yfinance 对该符号只返回单行时作为降级源。"""
    with _AK_SEM:
        return _retry(lambda: _ak().forex_hist_em(symbol=code), attempts=2, delay=1.0)


# ---------------------------------------------------------------- 全市场列表（涨跌家数）
_SINA_LIST_URL = (
    "http://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "Market_Center.getHQNodeData?page={page}&num=100&sort=mktcap&asc=0&node=hs_a"
)


def fetch_stock_list_full(cache_dir, cache_hours: float = 0.1, force: bool = False) -> pd.DataFrame:
    """全市场 A 股列表（新浪；单页上限 100 条，全市场约 55 页，逐页翻到空页为止）。

    注意：tradingagents.xu.datasource.fetch_stock_list 只翻 30 页（=3000 只），
    用于涨跌家数会漏掉小市值部分，故此处单独实现全量版本。
    """
    from pathlib import Path

    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    fp = cache_dir / "stock_list_full.csv"
    if not force and fp.exists():
        age_h = (time.time() - fp.stat().st_mtime) / 3600
        if age_h <= cache_hours:
            try:
                return pd.read_csv(fp, dtype={"code": str})
            except Exception:  # noqa: BLE001
                pass

    rows: list[dict] = []
    page = 1
    while page <= 80:
        arr = None
        for _attempt in range(2):
            try:
                r = requests.get(_SINA_LIST_URL.format(page=page), headers={"User-Agent": _UA}, timeout=15)
                arr = json.loads(r.text) if r.text.strip().startswith("[") else []
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.5)
        if not arr:
            break
        for x in arr:
            try:
                rows.append({
                    "code": str(x.get("code", "")).zfill(6),
                    "name": str(x.get("name", "")),
                    "pct": float(x.get("changepercent") or 0),
                    "price": float(x.get("trade") or 0),
                })
            except (TypeError, ValueError):
                continue
        page += 1
        time.sleep(0.12)

    df = pd.DataFrame(rows).drop_duplicates("code") if rows else pd.DataFrame(columns=["code", "name", "pct", "price"])
    if len(df):
        df = df[df["code"].str.len() == 6]
        try:
            df.to_csv(fp, index=False)
        except Exception:  # noqa: BLE001
            pass
    return df


# ---------------------------------------------------------------- A股指数（腾讯直连）
INDEX_QUOTES = [
    ("sh000001", "上证指数"),
    ("sz399001", "深证成指"),
    ("sz399006", "创业板指"),
    ("sh000300", "沪深300"),
    ("sh000905", "中证500"),
    ("sh000852", "中证1000"),
]


def fetch_index_quotes() -> dict:
    """腾讯实时行情（含成交额，单位万元）。"""
    return xu_ds.fetch_quotes([c for c, _ in INDEX_QUOTES])


def fetch_index_kline(symbol: str, count: int = 120) -> pd.DataFrame:
    return xu_ds.fetch_kline(symbol, "day", count)


# ---------------------------------------------------------------- akshare 封装
def fetch_breadth_spot() -> pd.DataFrame:
    """全市场实时行情（涨跌幅/成交额），用于涨跌家数统计。"""
    with _AK_SEM:
        return _retry(lambda: _ak().stock_zh_a_spot_em(), attempts=2, delay=1.5)


def fetch_zt_pool(date: str) -> pd.DataFrame:
    with _AK_SEM:
        return _retry(lambda: _ak().stock_zt_pool_em(date=date.replace("-", "")), attempts=2, delay=1.0)


def fetch_cffex_rank_table(date: str) -> dict:
    """中金所持仓排名（前20席位多空持仓及增减）。返回 {合约: DataFrame}；无数据时为空 dict。"""
    with _AK_SEM:
        return _retry(
            lambda: _ak().get_cffex_rank_table(date=date.replace("-", ""), vars_list=["IF", "IH", "IC", "IM"]),
            attempts=2, delay=1.0,
        )


def fetch_cffex_daily(date: str) -> pd.DataFrame:
    with _AK_SEM:
        return _retry(lambda: _ak().get_cffex_daily(date=date.replace("-", "")), attempts=2, delay=1.0)


def fetch_futures_main(variety: str) -> pd.DataFrame:
    """新浪期货主力连续日线（如 IF0/IH0/IC0/IM0）。"""
    with _AK_SEM:
        return _retry(lambda: _ak().futures_zh_daily_sina(symbol=f"{variety}0"), attempts=3, delay=1.0)


def fetch_margin_sse(start_date: str, end_date: str) -> pd.DataFrame:
    with _AK_SEM:
        return _retry(
            lambda: _ak().stock_margin_sse(start_date=start_date.replace("-", ""), end_date=end_date.replace("-", "")),
            attempts=2, delay=1.0,
        )


def fetch_margin_szse(date: str) -> pd.DataFrame:
    with _AK_SEM:
        return _retry(lambda: _ak().stock_margin_szse(date=date.replace("-", "")), attempts=2, delay=1.0)


def fetch_etf_spot() -> pd.DataFrame:
    """场内 ETF 实时行情（含最新份额）。约 16 页，较慢（10~20s），调用方务必缓存。"""
    with _AK_SEM:
        return _retry(lambda: _ak().fund_etf_spot_em(), attempts=2, delay=2.0)


_QVIX_FUNCS = {
    "50": "index_option_50index_qvix",
    "300": "index_option_300index_qvix",
    "500": "index_option_500etf_qvix",
    "1000": "index_option_1000index_qvix",
}


def fetch_qvix_func(fn_name: str) -> pd.DataFrame:
    """按 akshare 函数名拉取 QVIX（不同标的的新鲜度不同，由 service 层择优）。"""
    with _AK_SEM:
        return _retry(lambda: getattr(_ak(), fn_name)(), attempts=2, delay=1.0)


def fetch_qvix(key: str) -> pd.DataFrame:
    fn_name = _QVIX_FUNCS[key]
    with _AK_SEM:
        return _retry(lambda: getattr(_ak(), fn_name)(), attempts=2, delay=1.0)


def fetch_option_board(symbol: str, end_month: str) -> pd.DataFrame:
    with _AK_SEM:
        return _retry(lambda: _ak().option_finance_board(symbol=symbol, end_month=end_month), attempts=2, delay=1.0)


def fetch_repo_rates(start_date: str, end_date: str) -> pd.DataFrame:
    with _AK_SEM:
        return _retry(
            lambda: _ak().repo_rate_hist(start_date=start_date, end_date=end_date),
            attempts=2, delay=1.0,
        )


def fetch_repo_rate_query() -> pd.DataFrame:
    """回购定盘利率（无 FDR 列，repo_rate_hist 不可用时的降级源，仅 FR001/FR007/FR014）。"""
    with _AK_SEM:
        return _retry(lambda: _ak().repo_rate_query(symbol="回购定盘利率"), attempts=2, delay=1.0)


def fetch_shrzgm() -> pd.DataFrame:
    with _AK_SEM:
        return _retry(lambda: _ak().macro_china_shrzgm(), attempts=2, delay=1.5)


def fetch_money_supply() -> pd.DataFrame:
    with _AK_SEM:
        return _retry(lambda: _ak().macro_china_money_supply(), attempts=2, delay=1.5)


def fetch_industry_flow() -> pd.DataFrame:
    with _AK_SEM:
        return _retry(lambda: _ak().stock_fund_flow_industry(symbol="即时"), attempts=2, delay=1.0)


def fetch_hsgt_summary() -> pd.DataFrame:
    with _AK_SEM:
        return _retry(lambda: _ak().stock_hsgt_fund_flow_summary_em(), attempts=2, delay=1.0)


def fetch_hsgt_hist() -> pd.DataFrame:
    with _AK_SEM:
        return _retry(lambda: _ak().stock_hsgt_hist_em(symbol="北向资金"), attempts=2, delay=1.5)


def fetch_ggcg() -> pd.DataFrame:
    """高管/股东持股变动（全市场历史，抓取较慢 30~60s，务必长缓存）。"""
    with _AK_SEM:
        return _retry(lambda: _ak().stock_ggcg_em(symbol="全部"), attempts=1, delay=1.0)


def fetch_repurchase() -> pd.DataFrame:
    with _AK_SEM:
        return _retry(lambda: _ak().stock_repurchase_em(), attempts=2, delay=1.5)


def fetch_index_valuation(code: str) -> pd.DataFrame:
    """中证指数官网估值（市盈率/股息率，近约 20 个交易日）。"""
    with _AK_SEM:
        return _retry(lambda: _ak().stock_zh_index_value_csindex(symbol=code), attempts=2, delay=1.0)
