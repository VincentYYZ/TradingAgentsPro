import json

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.xu_routes import router
from tradingagents.xu import datasource, service


def test_minute_fetch_uses_minute_endpoint_and_fallback(monkeypatch):
    urls = []

    def fake_get(url, **kwargs):
        urls.append(url)
        if len(urls) == 1:
            raise RuntimeError("unavailable")
        return json.dumps({"data": {"sz002594": {"m5": [
            ["202612251455", "74.6", "74.7", "74.8", "74.5", "120"],
        ]}}})

    monkeypatch.setattr(datasource, "_get", fake_get)
    frame = datasource.fetch_kline("sz002594", "m5")
    assert len(urls) == 2
    assert all("/kline/mkline?param=sz002594,m5,,320" in url for url in urls)
    assert frame.iloc[0]["date"] == pd.Timestamp("2026-12-25 14:55")
    assert frame.iloc[0]["high"] == 74.8


@pytest.mark.parametrize(("period", "expected"), [
    ("day", "2026-12-25"), ("week", "2026-12-25"),
    ("month", "2026-12-25"), ("m15", "2026-12-25 14:45"),
])
def test_stock_candles_api_periods(period, expected, tmp_path, monkeypatch):
    monkeypatch.setenv("XU_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("XU_KLINE_CACHE_HOURS", "6")
    calls = []

    def fake_cached(symbol, interval, count, cache, **kwargs):
        calls.append((symbol, interval, count, kwargs))
        return pd.DataFrame([{
            "date": pd.Timestamp("2026-12-25 14:45"), "open": 74.0, "close": 75.0,
            "high": 76.0, "low": 73.0, "volume": 123.0,
        }])

    monkeypatch.setattr(service, "cached_kline", fake_cached)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        response = client.get("/v1/xu/stock/002594/candles", params={"period": period})
        assert response.status_code == 200
        result = response.json()
        assert result["period"] == period and result["adjust"] == "none"
        assert result["candles"][0]["date"] == expected
        assert result["candles"][0]["volume"] == 123
        assert calls[0][0:3] == ("sz002594", period, 320)
        assert calls[0][3]["cache_hours"] == (0.05 if period == "m15" else 6)
        assert client.get("/v1/xu/stock/002594/candles?period=bad").status_code == 400
        assert client.get("/v1/xu/stock/920021/candles").status_code == 400


def test_stock_candles_rejects_invalid_values(monkeypatch):
    monkeypatch.setattr(service, "cached_kline", lambda *args, **kwargs: pd.DataFrame([{
        "date": pd.Timestamp("2026-12-25"), "open": float("nan"), "close": 75.0,
        "high": 76.0, "low": 73.0, "volume": 123.0,
    }]))
    with pytest.raises(ValueError, match="无效"):
        service.stock_candles("002594")
