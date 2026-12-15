"""Adjusted daily data for reproducible factor-search experiments."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from tradingagents.xu.datasource import _get
from scripts.factor_profiles import NAMES, SUGON, Profile


# Backward-compatible defaults for existing callers and archived Sugon experiments.
TARGET = SUGON.target
UNIVERSE = SUGON.universe
HOSTS = (
    "https://web.ifzq.gtimg.cn",
    "https://proxy.finance.qq.com/ifzqgtimg",
    "https://ifzq.gtimg.cn",
)


def parse_rows(payload: dict, symbol: str) -> tuple[list, str]:
    node = payload.get("data", {}).get(symbol, {})
    key = "qfqday" if "qfqday" in node else "day"
    rows = node.get(key)
    if not isinstance(rows, list):
        raise ValueError(f"{symbol}: missing daily data")
    if key == "qfqday" and not rows and node.get("day"):
        raise ValueError(f"{symbol}: refusing unadjusted fallback")
    return rows, key


def fetch_adjusted(symbol: str, start: str, end: str) -> tuple[pd.Series, list]:
    """Page bounded intervals; never silently use raw data for empty qfq data."""
    cursor, stop = pd.Timestamp(start), pd.Timestamp(end)
    observations, sources = {}, []
    while cursor <= stop:
        page_end = min(cursor + pd.Timedelta(days=599), stop)
        param = f"{symbol},day,{cursor.date()},{page_end.date()},640,qfq"
        error = None
        for host in HOSTS:
            url = f"{host}/appstock/app/fqkline/get?param={param}"
            try:
                rows, key = parse_rows(
                    json.loads(_get(url, retries=1, timeout=15)), symbol
                )
                break
            except (RuntimeError, ValueError, TypeError) as exc:
                error = exc
        else:
            raise RuntimeError(f"{symbol}: all Tencent endpoints failed: {error}")
        for row in rows:
            day, price = pd.Timestamp(row[0]), float(row[2])
            if not cursor <= day <= page_end:
                raise ValueError(f"{symbol}: out-of-page date {day}")
            if day in observations or not np.isfinite(price) or price <= 0:
                raise ValueError(f"{symbol}: duplicate date or invalid price {day}")
            observations[day] = price
        sources.append({"url": url, "key": key, "rows": len(rows)})
        cursor = page_end + pd.Timedelta(days=1)
        time.sleep(0.12)
    series = pd.Series(observations, name=symbol, dtype=float).sort_index()
    if series.empty:
        raise ValueError(f"{symbol}: no observations")
    return series, sources


def validate_panel(panel: pd.DataFrame, target: str = TARGET) -> pd.DataFrame:
    if not isinstance(panel.index, pd.DatetimeIndex) or not panel.index.is_unique:
        raise ValueError("Price dates must be unique DatetimeIndex")
    if target not in panel or "sh000300" not in panel:
        raise ValueError("Target and trading-calendar index are required")
    panel = panel.sort_index()
    values = panel.to_numpy(dtype=float)
    finite = values[~np.isnan(values)]
    if not np.isfinite(finite).all() or (finite <= 0).any():
        raise ValueError("Prices must be positive and finite (or missing)")
    # The index calendar prevents suspended stocks from making multi-day returns
    # look like single-day moves. No price/return imputation is performed.
    return panel.reindex(panel["sh000300"].dropna().index)


def load_panel(
    start: str, end: str, cache_dir: Path, offline: bool = False,
    refresh: bool = False, progress=print, *, profile: Profile = SUGON,
) -> tuple[pd.DataFrame, dict]:
    if pd.Timestamp(start) >= pd.Timestamp(end):
        raise ValueError("start must precede end")
    if pd.Timestamp(end).date() > datetime.now().date():
        raise ValueError("end cannot be in the future")
    cache_dir.mkdir(parents=True, exist_ok=True)
    series, audit, failures = {}, {}, {}
    target = profile.target
    for code in [target, *profile.universe]:
        fp = cache_dir / f"{code}_{start}_{end}_qfq.csv"
        meta_fp = fp.with_suffix(".json")
        try:
            if fp.exists() and meta_fp.exists() and not refresh:
                raw = pd.read_csv(fp, index_col=0, parse_dates=True)
                s = raw.iloc[:, 0].rename(code)
                metadata = json.loads(meta_fp.read_text(encoding="utf-8"))
                if metadata["sha256"] != hashlib.sha256(fp.read_bytes()).hexdigest():
                    raise ValueError("cache checksum mismatch")
            else:
                if offline:
                    raise ValueError("no cached data in offline mode")
                s, sources = fetch_adjusted(code, start, end)
                s.to_csv(fp, index_label="date")
                metadata = {
                    "sources": sources, "adjust": "qfq",
                    "fetched_at": datetime.now(timezone.utc).isoformat(),
                    "first": str(s.index.min().date()),
                    "last": str(s.index.max().date()),
                    "sha256": hashlib.sha256(fp.read_bytes()).hexdigest(),
                }
                meta_fp.write_text(json.dumps(metadata, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
            if s.index.max() < pd.Timestamp(end) - pd.Timedelta(days=10):
                raise ValueError("stale series: last date too far before requested end")
            series[code], audit[code] = s, metadata
            progress(f"{NAMES[code]}: {len(s)} rows")
        except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
            if code in (target, "sh000300"):
                raise RuntimeError(f"Required series {code}: {exc}") from exc
            failures[code] = str(exc)
            progress(f"SKIP {NAMES[code]}: {exc}")
    panel = validate_panel(pd.DataFrame(series), target)
    for code in list(panel):
        if code != target and panel[code].notna().mean() < 0.95:
            failures[code] = "coverage below 95% of index calendar"
            panel = panel.drop(columns=code)
    audit = {code: audit[code] for code in panel}
    returns = np.log(panel / panel.shift(1))
    jumps = [
        {"code": code, "date": str(day.date()), "log_return": float(value)}
        for code in returns for day, value in returns[code].items()
        if pd.notna(value) and abs(value) > 0.25
    ]
    return panel, {
        "target": target, "target_name": profile.name,
        "requested_start": start, "requested_end": end,
        "actual_start": str(panel.index.min().date()),
        "actual_end": str(panel.index.max().date()),
        "source": "Tencent fqkline via TradingAgents-AShare datasource._get",
        "adjust": "qfq", "series": audit, "excluded": failures,
        "large_moves_for_review": jumps,
        "calendar_rows": len(panel),
        "missing_prices": panel.isna().sum().to_dict(),
    }
