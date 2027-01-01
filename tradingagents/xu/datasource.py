# -*- coding: utf-8 -*-
"""数据层：腾讯行情/K线 + 新浪（东财备胎）股票列表，本地缓存。

- K线：web.ifzq.gtimg.cn（指数/个股通用，含当日盘中未收盘数据）
- 实时：qt.gtimg.cn
- 股票列表：新浪 quotes_service（含代码/名称/市值/涨跌幅，一次拉全市场）
- 回测支持：cut_asof（按截止日截断）+ estimate_kline_count（拉取根数估算）

移植自 xu-agent（`xuagent/datasource.py`），缓存目录由调用方传入（默认 `<repo>/data_cache_xu`）。
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
CN_TZ = ZoneInfo("Asia/Shanghai")


def close_cutoff(now: datetime | None = None) -> datetime:
    now = now or datetime.now(CN_TZ)
    cutoff = now.replace(hour=15, minute=5, second=0, microsecond=0)
    return cutoff if now >= cutoff else cutoff - timedelta(days=1)


def completed_days(df: pd.DataFrame, now: datetime | None = None) -> pd.DataFrame:
    """仅供技术指标使用；实时行情、图表继续保留当日预览。"""
    return cut_asof(df, close_cutoff(now).date().isoformat())

# 网络策略：直连优先、系统代理兜底（部分财经站点直连与代理表现不同）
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
def fetch_quotes(symbols: list[str], *, retries: int = 4, timeout: int = 15) -> dict:
    """腾讯实时行情。symbols 形如 ['sh000001','sz002594']。返回 {symbol: {name, price, pct, ...}}"""
    out = {}
    for i in range(0, len(symbols), 40):
        part = symbols[i : i + 40]
        txt = _get("https://qt.gtimg.cn/q=" + ",".join(part), enc="gbk", retries=retries, timeout=timeout)
        for line in txt.strip().split(";"):
            if "=" not in line:
                continue
            var = line.split("=")[0].strip()
            if not var.startswith("v_"):
                continue
            f = line.split('="')[1].rstrip('"').split("~")
            if len(f) < 45:
                continue
            def _num(idx: int):
                try:
                    value = float(f[idx])
                    return value if value == value else None
                except (IndexError, TypeError, ValueError):
                    return None

            out[var[2:]] = {
                "name": f[1], "price": float(f[3]), "prev_close": float(f[4]),
                "pct": float(f[32]), "high": float(f[33]), "low": float(f[34]),
                "volume": float(f[6]), "amount": float(f[37]) if f[37] else 0.0,
                "time": f[30],
                "mktcap": _num(45), "float_mktcap": _num(44),
                "pe_dynamic": _num(52), "pe_ttm": _num(39), "pb": _num(46),
            }
    return out


# ---------------------------------------------------------------- K线
_QFQ_HOSTS = ("https://web.ifzq.gtimg.cn", "https://proxy.finance.qq.com/ifzqgtimg",
              "https://ifzq.gtimg.cn")
_qfq_retry_at: dict[str, float] = {}


def _qfq_page(symbol: str, count: int, start: str = "", end: str = "") -> list:
    for host in _QFQ_HOSTS:
        if time.monotonic() < _qfq_retry_at.get(host, 0):
            continue
        url = f"{host}/appstock/app/fqkline/get?param={symbol},day,{start},{end},{count},qfq"
        try:
            payload = json.loads(_get(url, retries=1, timeout=6))
        except (RuntimeError, ValueError):
            _qfq_retry_at[host] = time.monotonic() + 120
            continue
        data = payload.get("data") if isinstance(payload, dict) else None
        node = data.get(symbol) if isinstance(data, dict) else None
        if not isinstance(node, dict):
            continue
        # 从未除权的股票可能只有 day；不能用 day 替代显式返回空值的 qfqday。
        rows = node.get("qfqday", node.get("day"))
        if isinstance(rows, list) and (rows or (start and not node.get("day"))):
            return rows
    raise RuntimeError(f"{symbol} 腾讯前复权日线不可用")


def fetch_kline(symbol: str, period: str = "day", count: int = 320, *, qfq: bool = False) -> pd.DataFrame:
    """腾讯K线；个股结构分析显式请求前复权日线，其余调用默认不复权。"""
    minutes = ("m1", "m5", "m15", "m30", "m60")
    if qfq:
        if period != "day" or not 1 <= count <= 1000:
            raise ValueError("前复权仅支持 1 至 1000 根日线")
        rows = _qfq_page(symbol, min(640, count))
        if count > 640 and len(rows) == 640:
            end = pd.Timestamp(min(r[0] for r in rows)) - pd.Timedelta(days=1)
            start = end - pd.Timedelta(days=699)
            older = _qfq_page(symbol, 640, str(start.date()), str(end.date()))
            rows = [r for r in older if str(start.date()) <= r[0] <= str(end.date())] + rows
    elif period in minutes:
        errors = []
        for host in ("https://ifzq.gtimg.cn", "https://proxy.finance.qq.com/ifzqgtimg", "https://web.ifzq.gtimg.cn"):
            url = f"{host}/appstock/app/kline/mkline?param={symbol},{period},,{count}"
            try:
                node = json.loads(_get(url, retries=1, timeout=5))["data"][symbol]
                rows = node[period]
                if not isinstance(rows, list) or not rows:
                    raise ValueError("返回数据为空")
                break
            except (KeyError, ValueError, TypeError, RuntimeError) as exc:
                errors.append(f"{host}: {exc}")
        else:
            raise RuntimeError("分钟K线数据源不可用：" + "; ".join(errors))
    elif period in ("day", "week", "month"):
        url = f"https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param={symbol},{period},,,{count}"
        node = json.loads(_get(url))["data"][symbol]
        rows = node[period]
    else:
        raise ValueError(f"不支持的K线周期：{period}")
    df = pd.DataFrame(
        [{"date": r[0], "open": float(r[1]), "close": float(r[2]),
          "high": float(r[3]), "low": float(r[4]), "volume": float(r[5])} for r in rows]
    )
    df["date"] = pd.to_datetime(df["date"], format="%Y%m%d%H%M" if period in minutes else None)
    if qfq:
        if not (df[["open", "close", "high", "low"]] > 0).all().all():
            raise ValueError(f"{symbol} 前复权价格无效，无法模拟")
        df = df.drop_duplicates("date")
    df = df.sort_values("date")
    return (df.tail(count) if qfq else df).reset_index(drop=True)


def cached_kline(symbol: str, period: str, count: int, cache_dir: Path,
                 cache_hours: float = 6.0, force: bool = False,
                 min_rows: int | None = None, *, qfq: bool = False) -> pd.DataFrame:
    """带缓存的K线获取。前复权缓存与行情快照更新的不复权文件隔离。

    min_rows：回测需要更长历史时要求的最小根数（缓存不足则重新拉取）。
    """
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    fp = cache_dir / f"{symbol}_{'qfq' if qfq else ''}{period}.csv"
    need = int(min_rows) if min_rows else min(int(count), 100)
    if not force and fp.exists():
        now_ts = time.time()
        cached_at = fp.stat().st_mtime
        age_h = (now_ts - cached_at) / 3600
        if age_h <= cache_hours:
            try:
                df = pd.read_csv(fp, parse_dates=["date"])
                # 当日盘中缓存不能在过了收盘确认时间后继续作为收盘数据使用。
                stale = False
                if period in ("day", "week") and len(df):
                    ready = pd.Timestamp(df.date.iat[-1]).normalize().tz_localize(CN_TZ) + pd.Timedelta(hours=15, minutes=5)
                    if period == "week":
                        ready += pd.Timedelta(days=4 - ready.weekday())
                    # The qfq provider can omit today's bar from an intraday response.
                    if qfq:
                        ready = max(ready, close_cutoff(datetime.fromtimestamp(now_ts, CN_TZ)))
                    stale = cached_at < ready.timestamp() <= now_ts
                if len(df) >= need and not stale:
                    return df
            except Exception:  # noqa: BLE001
                pass
    df = fetch_kline(symbol, period, count, qfq=qfq)
    try:
        df.to_csv(fp, index=False)
    except Exception:  # noqa: BLE001
        pass
    return df


def batch_klines(symbols: list[str], cache_dir: Path, period: str = "day",
                 count: int = 320, cache_hours: float = 6.0, workers: int = 10,
                 progress_cb=None, min_rows: int | None = None,
                 force: bool = False, *, qfq: bool = False) -> dict[str, pd.DataFrame]:
    """并发拉取多只股票K线（带缓存）。progress_cb(done, total)。"""
    out: dict[str, pd.DataFrame] = {}
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {
            ex.submit(cached_kline, s, period, count, cache_dir, cache_hours, force, min_rows, qfq=qfq): s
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
        while page <= 30:
            txt = _get(SINA_LIST_URL.format(page=page), enc="utf-8")
            arr = json.loads(txt) if txt.strip().startswith("[") else []
            if not arr:
                break
            for x in arr:
                rows.append({
                    "code": str(x.get("code", "")).zfill(6),
                    "name": str(x.get("name", "")),
                    "mktcap": float(x.get("mktcap") or 0) * 1e4,  # 新浪单位：万元
                    "pct": float(x.get("changepercent") or 0),
                    "price": float(x.get("trade") or 0),
                })
            page += 1
            time.sleep(0.15)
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
    if len(df):
        df = df[df["code"].str.len() == 6]
        try:
            df.to_csv(fp, index=False)
        except Exception:  # noqa: BLE001
            pass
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


# ---------------------------------------------------------------- 回测辅助
def cut_asof(df: pd.DataFrame | None, asof: str | None) -> pd.DataFrame | None:
    """按回测截止日截断K线（asof 为空/非法时原样返回，便于调用方链式使用）。"""
    if df is None or not asof:
        return df
    try:
        ts = pd.Timestamp(str(asof))
    except Exception:  # noqa: BLE001
        return df
    if pd.isna(ts):
        return df
    return df[df["date"] <= ts].reset_index(drop=True)


def estimate_kline_count(asof: str | None, base: int, cap: int = 1000) -> int:
    """回测截止日较早时自动加大拉取根数：base + 截止日至今交易日数（上限 cap）。"""
    if not asof:
        return int(base)
    try:
        ts = pd.Timestamp(str(asof))
    except Exception:  # noqa: BLE001
        return int(base)
    if pd.isna(ts):
        return int(base)
    calendar_days = max(0, (pd.Timestamp.today().normalize() - ts.normalize()).days)
    trading_days = int(calendar_days * 250 / 365)
    return int(min(cap, max(int(base), int(base) + trading_days)))
