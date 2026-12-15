# -*- coding: utf-8 -*-
"""数据层：腾讯行情/K线 + 东财股票列表，本地缓存。

- K线：web.ifzq.gtimg.cn（指数/个股通用，含当日盘中未收盘数据）
- 实时：qt.gtimg.cn
- 股票列表：东财 push2（含代码/名称/市值/涨跌幅，一次拉全市场）
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd
import requests

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"

# 本机环境配置了系统代理（127.0.0.1:7897）：腾讯/申万/新浪 直连可用；
# 部分财经站点（东财 push2）直连与代理都不稳，故采用「直连优先、代理兜底」。
_DIRECT = requests.Session()
_DIRECT.trust_env = False
_PROXY = requests.Session()  # 默认读取环境代理


def _get(url: str, enc: str = "utf-8", retries: int = 4, timeout: int = 15) -> str:
    last = None
    for i in range(retries):
        for sess in (_DIRECT, _PROXY):
            try:
                r = sess.get(url, headers={"User-Agent": UA}, timeout=timeout)
                r.raise_for_status()
                r.encoding = enc
                return r.text
            except Exception as e:  # noqa: BLE001
                last = e
        time.sleep(0.6 + i * 0.8)
    raise RuntimeError(f"请求失败: {url} -> {last}")


# ---------------------------------------------------------------- 实时行情
def fetch_quotes(symbols: list[str]) -> dict:
    """腾讯实时行情。symbols 形如 ['sh000001','sz002594']。返回 {symbol: {name, price, pct, ...}}"""
    out = {}
    for i in range(0, len(symbols), 40):
        part = symbols[i : i + 40]
        txt = _get("https://qt.gtimg.cn/q=" + ",".join(part), enc="gbk")
        for line in txt.strip().split(";"):
            if "=" not in line:
                continue
            var = line.split("=")[0].strip()
            if not var.startswith("v_"):
                continue
            f = line.split('="')[1].rstrip('"').split("~")
            if len(f) < 45:
                continue
            out[var[2:]] = {
                "name": f[1], "price": float(f[3]), "prev_close": float(f[4]),
                "pct": float(f[32]), "high": float(f[33]), "low": float(f[34]),
                "volume": float(f[6]), "amount": float(f[37]) if f[37] else 0.0,
                "time": f[30],
            }
    return out


# ---------------------------------------------------------------- K线
def fetch_kline(symbol: str, period: str = "day", count: int = 320) -> pd.DataFrame:
    """腾讯K线（不复权；指数/个股通用）。period: day/week/m60/m30/m15。"""
    url = f"https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param={symbol},{period},,,{count}"
    d = json.loads(_get(url))
    node = d["data"][symbol]
    key = period if period in node else list(node.keys())[0]
    rows = node[key]
    df = pd.DataFrame(
        [{"date": r[0], "open": float(r[1]), "close": float(r[2]),
          "high": float(r[3]), "low": float(r[4]), "volume": float(r[5])} for r in rows]
    )
    df["date"] = pd.to_datetime(df["date"])
    return df.sort_values("date").reset_index(drop=True)


def cached_kline(symbol: str, period: str, count: int, cache_dir: Path,
                 cache_hours: float = 6.0, force: bool = False,
                 min_rows: int | None = None) -> pd.DataFrame:
    """带缓存的K线获取。缓存文件 data_cache/kline/{symbol}_{period}.csv

    min_rows: 缓存最少需含多少根（回测拉长历史时用），默认 min(count, 100)。
    """
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    fp = cache_dir / f"{symbol}_{period}.csv"
    need = min_rows or min(count, 100)
    if not force and fp.exists():
        age_h = (time.time() - fp.stat().st_mtime) / 3600
        if age_h <= cache_hours:
            try:
                df = pd.read_csv(fp, parse_dates=["date"])
                if len(df) >= need:
                    return df
            except Exception:  # noqa: BLE001
                pass
    df = fetch_kline(symbol, period, count)
    df.to_csv(fp, index=False)
    return df


def cut_asof(df: pd.DataFrame, asof: str | None) -> pd.DataFrame:
    """按截止日期截断K线（回测用）：asof 形如 YYYY-MM-DD；为空/无效则原样返回。"""
    if df is None or df.empty or not asof:
        return df
    d = pd.to_datetime(str(asof).strip(), errors="coerce")
    if pd.isna(d):
        return df
    return df[df["date"] <= d].reset_index(drop=True)


def estimate_kline_count(asof: str | None, base: int, warmup: int = 220) -> int:
    """回测截止日：估算需拉取的K线根数（截止日至今交易日数 + 分析预热），上限 1000。"""
    if not asof:
        return base
    d = pd.to_datetime(str(asof).strip(), errors="coerce")
    if pd.isna(d):
        return base
    days = (pd.Timestamp.now().normalize() - d.normalize()).days
    if days <= 0:
        return base
    return min(1000, max(base, int(days * 0.75) + warmup))


def batch_klines(symbols: list[str], cache_dir: Path, period: str = "day",
                 count: int = 320, cache_hours: float = 6.0, workers: int = 10,
                 progress_cb=None, min_rows: int | None = None) -> dict[str, pd.DataFrame]:
    """并发拉取多只股票K线（带缓存）。progress_cb(done, total)。min_rows 见 cached_kline。"""
    out: dict[str, pd.DataFrame] = {}
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {
            ex.submit(cached_kline, s, period, count, cache_dir, cache_hours, False, min_rows): s
            for s in symbols
        }
        for fu in as_completed(futs):
            s = futs[fu]
            try:
                out[s] = fu.result()
            except Exception:  # noqa: BLE001
                out[s] = None
            done += 1
            if progress_cb:
                progress_cb(done, len(symbols))
    return out


# ---------------------------------------------------------------- 全市场股票列表
SINA_LIST_URL = (
    "http://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "Market_Center.getHQNodeData?page={page}&num=500&sort=mktcap&asc=0&node=hs_a"
)


def fetch_stock_list(cache_dir: Path, cache_hours: float = 12.0, force: bool = False) -> pd.DataFrame:
    """全市场A股列表：代码/名称/市值/涨跌幅（新浪源，东财为备胎）。缓存 stock_list.csv。"""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    fp = cache_dir / "stock_list.csv"
    if not force and fp.exists():
        age_h = (time.time() - fp.stat().st_mtime) / 3600
        if age_h <= cache_hours:
            try:
                return pd.read_csv(fp, dtype={"code": str})
            except Exception:  # noqa: BLE001
                pass

    rows = []
    try:
        page = 1
        empty_streak = 0
        while page <= 80:  # 新浪接口每页实际返回 ~100 条，需翻更多页才能覆盖全市场
            arr: list = []
            for attempt in range(3):  # 单页失败重试（限流/超时）
                try:
                    txt = _get(SINA_LIST_URL.format(page=page), enc="utf-8")
                    arr = json.loads(txt) if txt.strip().startswith("[") else []
                except Exception:  # noqa: BLE001
                    arr = []
                if arr:
                    break
                time.sleep(0.6 + attempt * 0.6)
            if not arr:
                empty_streak += 1
                if empty_streak >= 2:  # 连续两页为空才认为到底
                    break
                page += 1
                continue
            empty_streak = 0
            for x in arr:
                rows.append({
                    "code": str(x.get("code", "")).zfill(6),
                    "name": str(x.get("name", "")),
                    "mktcap": float(x.get("mktcap") or 0) * 1e4,  # 新浪单位：万元
                    "pct": float(x.get("changepercent") or 0),
                    "price": float(x.get("trade") or 0),
                })
            page += 1
            time.sleep(0.25)
    except Exception:  # noqa: BLE001
        rows = []

    if not rows:  # 备胎：东财 push2（部分网络环境不可用）
        page = 1
        while True:
            url = (
                "https://push2.eastmoney.com/api/qt/clist/get?pn={pn}&pz=200&po=1&np=1&fltt=2&invt=2"
                "&fid=f20&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"
                "&fields=f12,f14,f20,f3,f2".format(pn=page)
            )
            d = json.loads(_get(url))
            diff = (d.get("data") or {}).get("diff") or []
            if not diff:
                break
            for x in diff:
                rows.append({
                    "code": str(x["f12"]),
                    "name": str(x["f14"]),
                    "mktcap": float(x.get("f20") or 0),
                    "pct": float(x.get("f3") or 0),
                    "price": float(x.get("f2") or 0),
                })
            if len(diff) < 200 or page > 40:
                break
            page += 1
            time.sleep(0.25)

    df = pd.DataFrame(rows).drop_duplicates("code")
    df = df[df["code"].str.len() == 6]
    if len(df) < 2000 and fp.exists():
        # 抓取不完整（分页被截断/限流）：保留旧缓存，避免把全市场列表写坏
        try:
            old = pd.read_csv(fp, dtype={"code": str})
            if len(old) > len(df):
                return old
        except Exception:  # noqa: BLE001
            pass
    df.to_csv(fp, index=False)
    return df


def to_tencent_symbol(code: str) -> str:
    """6 位代码 -> 腾讯符号（sh/sz/bj 前缀）。"""
    code = str(code).zfill(6)
    if code.startswith(("6", "9")):
        return "sh" + code
    if code.startswith(("0", "2", "3")):
        return "sz" + code
    if code.startswith(("4", "8")):
        return "bj" + code
    return "sh" + code
