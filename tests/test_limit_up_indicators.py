import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.limit_up_routes import router
from tradingagents import limit_up, limit_up_indicators as indicators
from tradingagents.xu import service


@pytest.fixture
def snapshot(monkeypatch, tmp_path):
    snap = {
        "date": "2026-12-25", "updated": "2026-12-25 16:30:00",
        "zt_pool": [{"code": "600001", "name": "甲"}, {"code": "300001", "name": "创业板"}],
        "zb_pool": [{"code": "600001", "name": "甲"}, {"code": "000002", "name": "乙"}],
        "dt_pool": [{"code": "600003", "name": "丙"}],
        "yzt_pool": [{"code": "600003", "name": "丙"}, {"code": "688001", "name": "科创板"}],
    }
    monkeypatch.setattr(limit_up, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr(limit_up, "get_day", lambda date=None: snap if date in (None, snap["date"]) else None)
    monkeypatch.setattr(service, "_cache_dir", lambda: tmp_path)
    return snap


def test_deduplicates_four_pools_and_excludes_non_main_board(snapshot, monkeypatch):
    calls = []

    def fake_payload(cfg, cache, code, **kwargs):
        calls.append((code, kwargs["asof"]))
        if code == "600003":
            return {"asof": "2026-12-24", "close": 9}
        return {"asof": kwargs["asof"], "close": 10, "dif": float("nan"), "bottom_status": "70"}

    monkeypatch.setattr(service, "_stock_payload", fake_payload)
    result = indicators.get_indicators("2026-12-25")
    assert sorted(calls) == [("000002", "2026-12-25"), ("600001", "2026-12-25"), ("600003", "2026-12-25")]
    assert result["items"]["600001"]["bottom_status"] == "70"
    assert result["items"]["600001"]["dif"] is None
    assert result["items"]["600003"] is None
    assert result["missing"] == ["600003"]

    assert indicators.get_indicators("2026-12-25") == result
    assert len(calls) == 3
    snapshot["updated"] = "2026-12-25 17:00:00"
    indicators.get_indicators("2026-12-25")
    assert len(calls) == 6


def test_historical_indicators_cut_off_future_bars_and_use_qfq(monkeypatch, tmp_path):
    dates = pd.bdate_range("2026-01-01", periods=210)
    values = np.arange(len(dates), dtype=float)
    close = 20 + values * 0.05 + np.sin(values / 5)
    frame = pd.DataFrame({
        "date": dates, "open": close - 0.1, "close": close,
        "high": close + 0.2, "low": close - 0.2, "volume": 1000 + values,
    })
    asof = dates[150].strftime("%Y-%m-%d")

    def fake_kline(*args, **kwargs):
        assert kwargs["qfq"] is True
        return frame

    monkeypatch.setattr(service, "cached_kline", fake_kline)
    result = indicators._one_indicator("600001", "甲", asof, service.get_config(), tmp_path)
    assert result["asof"] == asof
    assert result["close"] == pytest.approx(close[150], abs=0.01)
    expected = service.analyze(frame.iloc[:151].reset_index(drop=True), "甲", "600001")
    assert result["bottom_status"] == service._scan_status(expected["bottom"])


def test_intraday_qfq_cache_is_forced_after_close(snapshot, monkeypatch, tmp_path):
    kdir = tmp_path / "kline"
    kdir.mkdir()
    path = kdir / "sh600001_qfqday.csv"
    path.write_text("date,close\n", encoding="utf-8")
    intraday = datetime(2026, 12, 25, 14, 0, tzinfo=limit_up.CN_TZ).timestamp()
    os.utime(path, (intraday, intraday))
    seen = []

    def fake_payload(cfg, cache, code, **kwargs):
        seen.append(kwargs)
        return {"asof": kwargs["asof"], "close": 10}

    monkeypatch.setattr(service, "_stock_payload", fake_payload)
    indicators._one_indicator("600001", "甲", snapshot["date"], service.get_config(), tmp_path)
    assert seen[0]["force"] is True


def test_concurrent_requests_share_a_single_calculation(snapshot, monkeypatch):
    calls = []

    def fake_one(code, name, date, config, cache):
        calls.append(code)
        time.sleep(0.02)
        return {"asof": date}

    monkeypatch.setattr(indicators, "_one_indicator", fake_one)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: indicators.get_indicators(snapshot["date"]), range(2)))
    assert results[0] == results[1]
    assert sorted(calls) == ["000002", "600001", "600003"]


def test_api_invalid_or_absent_date(snapshot):
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    assert client.get("/v1/limit-up/indicators", params={"date": "../secret"}).status_code == 400
    assert client.get("/v1/limit-up/indicators", params={"date": "2026-12-24"}).status_code == 404
