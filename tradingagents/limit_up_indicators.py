"""Date-aligned Xu indicators for the four cached limit-up pools."""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, time as clock_time
from pathlib import Path
from threading import BoundedSemaphore, Lock

from tradingagents import limit_up
from tradingagents.xu import indicator_summary, service as xu_service
from tradingagents.xu.datasource import to_tencent_symbol

_POOLS = ("zt_pool", "zb_pool", "dt_pool", "yzt_pool")
_CACHE_VERSION = 1
_CACHE_SECONDS = 24 * 3600
_ERROR_RETRY_SECONDS = 3600
_WORKERS = 4
_fetch_limit = BoundedSemaphore(_WORKERS)
_locks_guard = Lock()
_locks: dict[str, Lock] = {}
logger = logging.getLogger(__name__)


def _day_lock(date: str) -> Lock:
    with _locks_guard:
        return _locks.setdefault(date, Lock())


def _validate_date(date: str) -> str:
    try:
        parsed = datetime.strptime(date, "%Y-%m-%d")
        if parsed.strftime("%Y-%m-%d") == date:
            return date
    except (TypeError, ValueError):
        pass
    raise ValueError("日期格式须为 YYYY-MM-DD")


def _stocks(snapshot: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for pool in _POOLS:
        for item in snapshot.get(pool) or []:
            if not isinstance(item, dict):
                continue
            code = str(item.get("code") or "")
            if re.fullmatch(r"\d{6}", code) and limit_up._is_tradable(code):
                out.setdefault(code, str(item.get("name") or code))
    return out


def _one_indicator(code: str, name: str, date: str, config: dict, cache: Path) -> dict | None:
    # A same-day intraday K-line must not be mistaken for a completed close.
    fp = cache / "kline" / f"{to_tencent_symbol(code)}_qfqday.csv"
    cutoff = datetime.combine(datetime.strptime(date, "%Y-%m-%d").date(),
                              clock_time(15, 5), limit_up.CN_TZ)
    force = False
    try:
        force = datetime.now(limit_up.CN_TZ) >= cutoff and fp.stat().st_mtime < cutoff.timestamp()
    except OSError:
        pass
    with _fetch_limit:
        payload = xu_service._stock_payload(config, cache, code, name=name, asof=date,
                                            force=force, min_bars=60)
    if not payload or payload.get("asof") != date:
        return None
    return indicator_summary.summarize(payload)


def _read_cache(path: Path, snapshot: dict) -> dict:
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        age = time.time() - path.stat().st_mtime
        if (cached.get("version") == _CACHE_VERSION and cached.get("date") == snapshot.get("date")
                and cached.get("snapshot_updated") == snapshot.get("updated")
                and isinstance(cached.get("items"), dict)
                and 0 <= age < (_ERROR_RETRY_SECONDS if cached.get("missing") else _CACHE_SECONDS)):
            return cached
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return {}


def _write_cache(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                         prefix=f".{path.stem}-", suffix=".tmp", delete=False) as handle:
            tmp = handle.name
            json.dump(value, handle, ensure_ascii=False, allow_nan=False)
        os.replace(tmp, path)
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)


def get_indicators(date: str | None = None) -> dict:
    """Build and cache indicators for all unique stocks in a saved daily snapshot."""
    if date:
        _validate_date(date)
    snapshot = limit_up.get_day(date)
    if not snapshot:
        raise LookupError("该日期暂无涨停统计缓存")
    actual_date = _validate_date(str(snapshot.get("date") or ""))
    stocks = _stocks(snapshot)
    path = limit_up.cache_dir() / "indicators" / f"{actual_date}.json"
    with _day_lock(actual_date):
        cached = _read_cache(path, snapshot)
        items = cached.get("items", {})
        pending = {code: name for code, name in stocks.items() if code not in items}
        if pending:
            config = xu_service.get_config()
            cache = xu_service._cache_dir()
            with ThreadPoolExecutor(max_workers=_WORKERS, thread_name_prefix="limit-indicator") as executor:
                futures = {
                    executor.submit(_one_indicator, code, name, actual_date, config, cache): code
                    for code, name in pending.items()
                }
                for future in as_completed(futures):
                    code = futures[future]
                    try:
                        items[code] = future.result()
                    except Exception:  # noqa: BLE001
                        items[code] = None
        items = {code: items.get(code) for code in stocks}
        result = {
            "version": _CACHE_VERSION, "date": actual_date,
            "snapshot_updated": snapshot.get("updated"),
            "updated": cached.get("updated") if cached and not pending else
                       datetime.now(limit_up.CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "items": items,
            "missing": [code for code, indicator in items.items() if indicator is None],
        }
        if not cached or pending:
            _write_cache(path, result)
        return result


def warm_cache(date: str | None = None) -> None:
    try:
        result = get_indicators(date)
        logger.info("[LimitUp] Indicators cached for %s: %s stocks, %s unavailable",
                    result["date"], len(result["items"]), len(result["missing"]))
    except LookupError:
        logger.info("[LimitUp] No daily statistics available to prewarm indicators")
    except Exception:  # noqa: BLE001
        logger.exception("[LimitUp] Indicator prewarm failed for %s", date or "latest")
