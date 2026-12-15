"""Intraday minute-bar kline and volume-price relationship analytics."""

from __future__ import annotations

import json
import math
import time
import urllib.request
from datetime import datetime, time as clock_time
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

from scripts.factor_live_model import SHANGHAI
from scripts.factor_profiles import INDICES, NAMES, PROFILES
from scripts.factor_search import ROOT

VALID_SCALES = (5, 15, 30, 60, 120, 240)
INDEX_LABELS = {
    "sh000001": "上证指数",
    "sz399001": "深证成指",
    "sz399006": "创业板指",
    "sz399317": "全A（国证A指）",
    "sh000688": "科创50",
    "sh000300": "沪深300",
    "sh000016": "上证50",
    "sh000905": "中证500",
    "sh000852": "中证1000",
    "sh000002": "上证A指",
    "sz399107": "深证A指",
    "sz399005": "中小100",
    "sh000009": "上证380",
}
SINA_URL = (
    "https://quotes.sina.cn/cn/api/json_v2.php/"
    "CN_MarketDataService.getKLineData?symbol={symbol}&scale={scale}&ma=no&datalen={datalen}"
)
DEFAULT_DATALEN = 1970
CACHE_DIR = ROOT / "data_cache_factor_live" / "intraday"


def normalize_symbol(raw: str) -> str:
    value = (raw or "").strip().lower()
    if value in PROFILES:
        return value
    for profile in PROFILES.values():
        if value in (profile.target, profile.target[2:], profile.key):
            return profile.target
    if value.startswith(("sh", "sz", "bj")) and len(value) == 8 and value[2:].isdigit():
        return value
    if len(value) == 6 and value.isdigit():
        if value.startswith("920"):
            return f"bj{value}"
        if value.startswith(("5", "6", "9")):
            return f"sh{value}"
        if value.startswith(("0", "1", "2", "3")):
            return f"sz{value}"
        if value.startswith(("4", "8")):
            return f"bj{value}"
    raise ValueError(f"不支持的股票代码格式：{raw}")


def is_index_symbol(symbol: str) -> bool:
    return symbol in INDEX_LABELS or symbol in INDICES or symbol.startswith(("sh000", "sz399"))


def symbol_label(symbol: str, name: str | None = None) -> str:
    return name or INDEX_LABELS.get(symbol) or NAMES.get(symbol) or symbol


def _clean_num(value: float | None, digits: int | None = None) -> float | None:
    if value is None or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return round(float(value), digits) if digits is not None else float(value)


def fetch_sina_minute_bars(
    symbol: str,
    scale: int,
    datalen: int = DEFAULT_DATALEN,
    timeout: int = 20,
) -> list[dict]:
    if scale not in VALID_SCALES:
        raise ValueError(f"仅支持 {VALID_SCALES} 分钟周期，收到：{scale}")
    url = SINA_URL.format(symbol=symbol, scale=scale, datalen=datalen)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://finance.sina.com.cn/",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    payload = json.loads(raw)
    if not isinstance(payload, list) or not payload:
        raise ValueError(f"{symbol} {scale}分钟线返回为空")
    return payload


def _is_market_hours(now: datetime) -> bool:
    if now.weekday() >= 5:
        return False
    t = now.time()
    return clock_time(9, 20) <= t <= clock_time(15, 15)


def _default_fetch(symbol: str, scale: int) -> list[dict]:
    if scale == 240:
        return fetch_sina_daily_with_amount(symbol)
    return fetch_sina_minute_bars(symbol, scale)


def fetch_sina_daily_with_amount(symbol: str, datalen: int = DEFAULT_DATALEN) -> list[dict]:
    """新浪日线本身不含成交额：用当日两段 120 分钟线汇总成交额/成交量补齐。"""
    daily = fetch_sina_minute_bars(symbol, 240, datalen)
    try:
        intraday = fetch_sina_minute_bars(symbol, 120, DEFAULT_DATALEN)
    except Exception:
        return daily
    amounts: dict[str, float] = {}
    volumes: dict[str, float] = {}
    for bar in intraday:
        day = str(bar.get("day", ""))[:10]
        if not day:
            continue
        try:
            amounts[day] = amounts.get(day, 0.0) + float(bar.get("amount") or 0.0)
            volumes[day] = volumes.get(day, 0.0) + float(bar.get("volume") or 0.0)
        except (TypeError, ValueError):
            continue
    for bar in daily:
        day = str(bar.get("day", ""))[:10]
        if day in amounts and amounts[day] > 0:
            bar["amount"] = str(amounts[day])
            if not bar.get("volume") and volumes.get(day):
                bar["volume"] = str(volumes[day])
    return daily


def load_minute_bars(
    symbol: str,
    scale: int,
    *,
    cache_dir: Path | None = None,
    force: bool = False,
    fetcher: Callable[[str, int], list[dict]] | None = None,
    clock: Callable[[], datetime] | None = None,
) -> tuple[list[dict], dict]:
    symbol = normalize_symbol(symbol)
    if scale not in VALID_SCALES:
        raise ValueError(f"仅支持 {VALID_SCALES} 分钟周期")
    now = (clock or (lambda: datetime.now(SHANGHAI)))()
    cdir = cache_dir or CACHE_DIR
    cache_file = cdir / f"{symbol}_{scale}m.json"
    ttl = 60 if _is_market_hours(now) else 600

    cached_payload = None
    if cache_file.exists():
        try:
            cached_payload = json.loads(cache_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cached_payload = None

    if not force and cached_payload and isinstance(cached_payload.get("bars"), list):
        age = time.time() - float(cached_payload.get("fetched_ts", 0))
        if age < ttl:
            return cached_payload["bars"], {
                "source": "cache",
                "fetched_at": cached_payload.get("fetched_at"),
                "warning": None,
            }

    fetch_fn = fetcher or _default_fetch
    try:
        bars = fetch_fn(symbol, scale)
        cdir.mkdir(parents=True, exist_ok=True)
        fetched_at = now.isoformat()
        cache_file.write_text(
            json.dumps(
                {
                    "symbol": symbol,
                    "scale": scale,
                    "fetched_at": fetched_at,
                    "fetched_ts": time.time(),
                    "bars": bars,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return bars, {"source": "sina", "fetched_at": fetched_at, "warning": None}
    except Exception as exc:
        if cached_payload and isinstance(cached_payload.get("bars"), list):
            return cached_payload["bars"], {
                "source": "cache_fallback",
                "fetched_at": cached_payload.get("fetched_at"),
                "warning": f"实时分钟线拉取失败，使用缓存快照：{exc}",
            }
        raise ValueError(f"获取 {symbol} {scale}分钟线失败：{exc}") from exc


def _classify_relation(change_pct: float | None, bar_ret: float | None, vol_ratio: float | None,
                       open_p: float, high_p: float, low_p: float, close_p: float) -> str:
    if change_pct is None or vol_ratio is None:
        return "—"
    body = abs(close_p - open_p)
    upper_shadow = high_p - max(open_p, close_p)
    if vol_ratio >= 1.25 and (-0.35 <= change_pct <= 0.35 or (change_pct > 0 and upper_shadow > body * 1.6 and (bar_ret or 0) < 0.35)):
        return "放量滞涨"
    if change_pct > 0.2:
        if vol_ratio >= 1.5:
            return "显著放量上涨"
        return "放量上涨" if vol_ratio >= 1.0 else "缩量上涨"
    if change_pct < -0.2:
        if vol_ratio >= 1.5:
            return "放量急跌"
        return "放量下跌" if vol_ratio >= 1.0 else "缩量回调"
    return "放量平盘" if vol_ratio >= 1.0 else "缩量横盘"


def analyze_intraday(
    raw_bars: list[dict],
    symbol: str,
    scale: int,
    start_date: str | None = None,
    end_date: str | None = None,
    meta: dict | None = None,
    name: str | None = None,
    last_days: int | None = None,
) -> dict:
    if not raw_bars:
        raise ValueError("分钟K线数据为空")

    df = pd.DataFrame(raw_bars).copy()
    for col in ("open", "high", "low", "close", "volume"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    if "amount" in df.columns:
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce")
    else:
        df["amount"] = np.nan

    df["dt"] = pd.to_datetime(df["day"], errors="coerce")
    df = df.dropna(subset=["dt", "open", "high", "low", "close", "volume"]).sort_values("dt")
    df = df.drop_duplicates(subset=["dt"], keep="last").reset_index(drop=True)
    if df.empty:
        raise ValueError("有效分钟K线数据为空")

    df["date"] = df["dt"].dt.strftime("%Y-%m-%d")
    df["hm"] = "全天" if scale == 240 else df["dt"].dt.strftime("%H:%M")
    df["prev_close"] = df["close"].shift(1)
    df["vol_ma5_slot"] = df.groupby("hm")["volume"].transform(
        lambda s: s.shift(1).rolling(5, min_periods=5).mean()
    )
    df["amount_ma5_slot"] = df.groupby("hm")["amount"].transform(
        lambda s: s.shift(1).rolling(5, min_periods=5).mean()
    )
    df["amount_prev_day"] = df.groupby("hm")["amount"].transform(lambda s: s.shift(1))
    df["volume_prev_day"] = df.groupby("hm")["volume"].transform(lambda s: s.shift(1))
    for k in range(1, 6):
        df[f"amount_prev{k}"] = df.groupby("hm")["amount"].transform(lambda s, k=k: s.shift(k))
        df[f"volume_prev{k}"] = df.groupby("hm")["volume"].transform(lambda s, k=k: s.shift(k))
        df[f"date_prev{k}"] = df.groupby("hm")["date"].transform(lambda s, k=k: s.shift(k))
    df["change_pct"] = np.where(
        df["prev_close"] > 0,
        (df["close"] / df["prev_close"] - 1.0) * 100.0,
        np.nan,
    )
    df["bar_return_pct"] = np.where(
        df["open"] > 0,
        (df["close"] / df["open"] - 1.0) * 100.0,
        np.nan,
    )
    df["amplitude_pct"] = np.where(
        df["prev_close"] > 0,
        (df["high"] - df["low"]) / df["prev_close"] * 100.0,
        np.where(df["open"] > 0, (df["high"] - df["low"]) / df["open"] * 100.0, np.nan),
    )

    available_start = str(df["date"].iloc[0])
    available_end = str(df["date"].iloc[-1])

    if not start_date and not end_date:
        end_dt = pd.Timestamp(available_end)
        default_start = (end_dt - pd.Timedelta(days=30)).strftime("%Y-%m-%d")
        start_date = max(available_start, default_start)
        end_date = available_end
    else:
        start_date = start_date or available_start
        end_date = end_date or available_end

    if start_date > end_date:
        raise ValueError(f"开始日期 {start_date} 不能晚于结束日期 {end_date}")

    sliced = df[(df["date"] >= start_date) & (df["date"] <= end_date)].copy()
    # 只保留最近 N 个交易日（例如面板默认的"近5交易日"）；
    # 5日同槽均量已在切片前按全量历史算好，截断不影响分母的lookback。
    if last_days and last_days > 0:
        uniq_dates = list(dict.fromkeys(sliced["date"].tolist()))
        if len(uniq_dates) > last_days:
            keep = set(uniq_dates[-last_days:])
            sliced = sliced[sliced["date"].isin(keep)].copy()
            if not sliced.empty:
                start_date = str(sliced["date"].iloc[0])
                end_date = str(sliced["date"].iloc[-1])
    scale_label = "日线" if scale == 240 else f"{scale}分钟"
    index_flag = is_index_symbol(symbol)
    # 全A指数（国证A指）用成交额衡量量能，其余标的用成交量
    vol_basis = "amount" if symbol == "sz399317" else "volume"
    if sliced.empty:
        return {
            "symbol": symbol,
            "name": symbol_label(symbol, name),
            "is_index": index_flag,
            "vol_basis": vol_basis,
            "scale": scale,
            "scale_label": scale_label,
            "start_date": start_date,
            "end_date": end_date,
            "available_start": available_start,
            "available_end": available_end,
            "meta": meta or {},
            "bars": [],
            "summary": None,
            "slot_summary": [],
            "warning": f"所选时间段 {start_date} 至 {end_date} 无可用数据（当前{scale_label}可用范围为 {available_start} ~ {available_end}）",
        }

    mean_vol = float(sliced["volume"].mean()) if len(sliced) else 0.0
    slot_means = sliced.groupby("hm")["volume"].mean().to_dict()

    bars_out = []
    for row in sliced.itertuples(index=False):
        vol_shares = float(row.volume)
        vol_lots = vol_shares / 100.0
        vol_wan_lots = vol_lots / 10000.0
        amt = float(row.amount) if pd.notna(row.amount) else None
        amt_yi = amt / 1e8 if amt is not None else None
        vwap = None if index_flag else ((amt / vol_shares) if (amt is not None and vol_shares > 0) else None)
        vol_ratio = (vol_shares / mean_vol) if mean_vol > 0 else None
        slot_mean = float(slot_means.get(row.hm, 0.0))
        slot_ratio = (vol_shares / slot_mean) if slot_mean > 0 else None
        ma5_slot = float(row.vol_ma5_slot) if pd.notna(row.vol_ma5_slot) and row.vol_ma5_slot > 0 else None
        vol_ratio_5d = (vol_shares / ma5_slot) if ma5_slot else None
        slot_ma5_wan = (ma5_slot / 1e6) if ma5_slot else None
        amount_ma5_slot = float(row.amount_ma5_slot) if pd.notna(row.amount_ma5_slot) and row.amount_ma5_slot > 0 else None
        amount_ratio_5d = (amt / amount_ma5_slot) if (amt is not None and amount_ma5_slot) else None
        slot_ma5_amount_yi = (amount_ma5_slot / 1e8) if amount_ma5_slot else None
        amt_prev = float(row.amount_prev_day) if pd.notna(row.amount_prev_day) and row.amount_prev_day > 0 else None
        amount_ratio_prev_day = (amt / amt_prev) if (amt is not None and amt_prev) else None
        prev_day_amount_yi = (amt_prev / 1e8) if amt_prev else None
        vol_prev = float(row.volume_prev_day) if pd.notna(row.volume_prev_day) and row.volume_prev_day > 0 else None
        volume_ratio_prev_day = (vol_shares / vol_prev) if vol_prev else None
        prev_day_volume_wan = (vol_prev / 1e6) if vol_prev else None
        if vol_basis == "amount":
            basis_ratio_5d = amount_ratio_5d
            basis_ratio_prev_day = amount_ratio_prev_day
        else:
            basis_ratio_5d = vol_ratio_5d
            basis_ratio_prev_day = volume_ratio_prev_day
        prev_days = []
        for k in range(1, 6):
            val = getattr(row, f"amount_prev{k}", None)
            vol_val = getattr(row, f"volume_prev{k}", None)
            day = getattr(row, f"date_prev{k}", None)
            prev_days.append({
                "offset": k,
                "date": str(day) if isinstance(day, str) and day else None,
                "amount_yi": _clean_num(float(val) / 1e8, 3) if (val is not None and pd.notna(val) and val > 0) else None,
                "volume_wan_lots": _clean_num(float(vol_val) / 1e6, 2) if (vol_val is not None and pd.notna(vol_val) and vol_val > 0) else None,
            })
        chg = float(row.change_pct) if pd.notna(row.change_pct) else None
        bar_ret = float(row.bar_return_pct) if pd.notna(row.bar_return_pct) else None
        amp = float(row.amplitude_pct) if pd.notna(row.amplitude_pct) else None
        rel_basis = basis_ratio_5d if basis_ratio_5d is not None else vol_ratio
        relation = _classify_relation(
            chg, bar_ret, rel_basis,
            float(row.open), float(row.high), float(row.low), float(row.close),
        )
        bars_out.append({
            "time": row.date if scale == 240 else row.dt.strftime("%Y-%m-%d %H:%M"),
            "date": row.date,
            "hm": row.hm,
            "open": _clean_num(float(row.open), 3),
            "high": _clean_num(float(row.high), 3),
            "low": _clean_num(float(row.low), 3),
            "close": _clean_num(float(row.close), 3),
            "prev_close": _clean_num(float(row.prev_close), 3) if pd.notna(row.prev_close) else None,
            "change_pct": _clean_num(chg, 2),
            "bar_return_pct": _clean_num(bar_ret, 2),
            "amplitude_pct": _clean_num(amp, 2),
            "volume_shares": _clean_num(vol_shares, 0),
            "volume_lots": _clean_num(vol_lots, 0),
            "volume_wan_lots": _clean_num(vol_wan_lots, 2),
            "amount": _clean_num(amt, 0),
            "amount_yi": _clean_num(amt_yi, 3),
            "prev_day_amount_yi": _clean_num(prev_day_amount_yi, 3),
            "prev_day_volume_wan_lots": _clean_num(prev_day_volume_wan, 2),
            "amount_ratio_prev_day": _clean_num(amount_ratio_prev_day, 2),
            "volume_ratio_prev_day": _clean_num(volume_ratio_prev_day, 2),
            "prev_days": prev_days,
            "vwap": _clean_num(vwap, 3),
            "vol_ratio": _clean_num(vol_ratio, 2),
            "slot_vol_ratio": _clean_num(slot_ratio, 2),
            "vol_ratio_5d": _clean_num(vol_ratio_5d, 2),
            "slot_ma5_wan_lots": _clean_num(slot_ma5_wan, 2),
            "amount_ratio_5d": _clean_num(amount_ratio_5d, 2),
            "slot_ma5_amount_yi": _clean_num(slot_ma5_amount_yi, 2),
            "basis_ratio_5d": _clean_num(basis_ratio_5d, 2),
            "basis_ratio_prev_day": _clean_num(basis_ratio_prev_day, 2),
            "relation": relation,
        })

    # Summary statistics
    valid_ret = sliced.dropna(subset=["change_pct"])
    corr_vol_ret = None
    corr_vol_abs = None
    if len(valid_ret) >= 3 and valid_ret["volume"].std() > 0 and valid_ret["change_pct"].std() > 0:
        corr_vol_ret = float(valid_ret["volume"].corr(valid_ret["change_pct"]))
        abs_ret = valid_ret["change_pct"].abs()
        if abs_ret.std() > 0:
            corr_vol_abs = float(valid_ret["volume"].corr(abs_ret))

    up_bars = valid_ret[valid_ret["change_pct"] > 0]
    down_bars = valid_ret[valid_ret["change_pct"] < 0]
    up_avg_wan = float(up_bars["volume"].mean() / 1e6) if len(up_bars) else None
    down_avg_wan = float(down_bars["volume"].mean() / 1e6) if len(down_bars) else None
    up_down_ratio = (up_avg_wan / down_avg_wan) if (up_avg_wan is not None and down_avg_wan) else None

    total_shares = float(sliced["volume"].sum())
    total_amt = float(sliced["amount"].sum()) if sliced["amount"].notna().any() else None
    max_idx = sliced["volume"].idxmax()
    min_idx = sliced["volume"].idxmin()
    max_row = sliced.loc[max_idx]
    min_row = sliced.loc[min_idx]

    anchor_base = sliced["prev_close"].iloc[0] if pd.notna(sliced["prev_close"].iloc[0]) else sliced["open"].iloc[0]
    range_ret = ((sliced["close"].iloc[-1] / anchor_base) - 1.0) * 100.0 if anchor_base > 0 else None

    # Four quadrants
    quadrants = []
    if mean_vol > 0 and len(valid_ret) > 0:
        defs = [
            ("放量上涨", (valid_ret["volume"] >= mean_vol) & (valid_ret["change_pct"] > 0)),
            ("缩量上涨", (valid_ret["volume"] < mean_vol) & (valid_ret["change_pct"] > 0)),
            ("放量下跌", (valid_ret["volume"] >= mean_vol) & (valid_ret["change_pct"] < 0)),
            ("缩量下跌", (valid_ret["volume"] < mean_vol) & (valid_ret["change_pct"] < 0)),
        ]
        n_valid = len(valid_ret)
        for label, mask in defs:
            sub = valid_ret[mask]
            quadrants.append({
                "label": label,
                "count": int(len(sub)),
                "pct": _clean_num(len(sub) / n_valid * 100.0, 1),
                "avg_change_pct": _clean_num(float(sub["change_pct"].mean()), 2) if len(sub) else None,
                "avg_vol_wan_lots": _clean_num(float(sub["volume"].mean() / 1e6), 2) if len(sub) else None,
            })

    # Slot summary (for 15/30/60/120m directly by hm, for 5m grouped by hour bucket, for daily by YYYY-MM)
    slot_summary = []
    slot_df = sliced.copy()
    if scale == 240:
        slot_df["slot"] = slot_df["date"].str.slice(0, 7)
    elif scale == 5:
        def _hour_bucket(hm: str) -> str:
            if hm <= "10:30":
                return "09:30-10:30"
            if hm <= "11:30":
                return "10:30-11:30"
            if hm <= "14:00":
                return "13:00-14:00"
            return "14:00-15:00"
        slot_df["slot"] = slot_df["hm"].map(_hour_bucket)
    else:
        slot_df["slot"] = slot_df["hm"]

    for slot_name, grp in slot_df.groupby("slot", sort=True):
        slot_vol = float(grp["volume"].sum())
        slot_summary.append({
            "slot": str(slot_name),
            "count": int(len(grp)),
            "avg_vol_wan_lots": _clean_num(float(grp["volume"].mean() / 1e6), 2),
            "vol_share_pct": _clean_num(slot_vol / total_shares * 100.0, 1) if total_shares > 0 else None,
            "avg_change_pct": _clean_num(float(grp["change_pct"].mean()), 2) if grp["change_pct"].notna().any() else None,
            "up_rate_pct": _clean_num(float((grp["change_pct"] > 0).sum() / grp["change_pct"].notna().sum() * 100.0), 1) if grp["change_pct"].notna().any() else None,
        })

    warning = meta.get("warning") if meta else None
    if start_date < available_start:
        trunc_msg = f"当前{scale_label}数据源最早仅到 {available_start}（所选起始日 {start_date} 早于可用范围，已展示可用部分）"
        warning = f"{warning}；{trunc_msg}" if warning else trunc_msg
    stale_days = (pd.Timestamp.now().normalize() - pd.Timestamp(available_end)).days
    if stale_days > 10:
        stale_msg = (f"数据源最新只到 {available_end}（距今 {stale_days} 天），该标的分钟/日线数据可能已停止更新，"
                     f"请勿当作实时行情")
        warning = f"{warning}；{stale_msg}" if warning else stale_msg
    if sliced["amount"].isna().all():
        no_amt = f"当前{scale_label}数据源未返回成交额，明细表「成交额(亿)」显示为 —（成交量与量比不受影响）"
        warning = f"{warning}；{no_amt}" if warning else no_amt

    time_fmt = "%Y-%m-%d" if scale == 240 else "%Y-%m-%d %H:%M"
    summary = {
        "bar_count": int(len(sliced)),
        "trading_days": int(sliced["date"].nunique()),
        "actual_start": str(sliced["date"].iloc[0]),
        "actual_end": str(sliced["date"].iloc[-1]),
        "range_open": _clean_num(float(sliced["open"].iloc[0]), 3),
        "range_high": _clean_num(float(sliced["high"].max()), 3),
        "range_low": _clean_num(float(sliced["low"].min()), 3),
        "range_close": _clean_num(float(sliced["close"].iloc[-1]), 3),
        "range_return_pct": _clean_num(range_ret, 2),
        "total_volume_lots": _clean_num(total_shares / 100.0, 0),
        "total_volume_wan_lots": _clean_num(total_shares / 1e6, 2),
        "avg_volume_lots": _clean_num(mean_vol / 100.0, 0),
        "avg_volume_wan_lots": _clean_num(mean_vol / 1e6, 2),
        "total_amount_yi": _clean_num(total_amt / 1e8, 2) if total_amt is not None else None,
        "max_volume_bar": {
            "time": max_row["dt"].strftime(time_fmt),
            "volume_wan_lots": _clean_num(float(max_row["volume"]) / 1e6, 2),
            "volume_lots": _clean_num(float(max_row["volume"]) / 100.0, 0),
            "change_pct": _clean_num(float(max_row["change_pct"]), 2) if pd.notna(max_row["change_pct"]) else None,
        },
        "min_volume_bar": {
            "time": min_row["dt"].strftime(time_fmt),
            "volume_wan_lots": _clean_num(float(min_row["volume"]) / 1e6, 2),
            "change_pct": _clean_num(float(min_row["change_pct"]), 2) if pd.notna(min_row["change_pct"]) else None,
        },
        "corr_vol_ret": _clean_num(corr_vol_ret, 3),
        "corr_vol_abs_ret": _clean_num(corr_vol_abs, 3),
        "up_avg_vol_wan": _clean_num(up_avg_wan, 2),
        "down_avg_vol_wan": _clean_num(down_avg_wan, 2),
        "up_down_vol_ratio": _clean_num(up_down_ratio, 2),
        "quadrants": quadrants,
    }

    return {
        "symbol": symbol,
        "name": symbol_label(symbol, name),
        "is_index": index_flag,
        "vol_basis": vol_basis,
        "scale": scale,
        "scale_label": scale_label,
        "start_date": start_date,
        "end_date": end_date,
        "available_start": available_start,
        "available_end": available_end,
        "meta": meta or {},
        "bars": bars_out,
        "summary": summary,
        "slot_summary": slot_summary,
        "warning": warning,
    }
