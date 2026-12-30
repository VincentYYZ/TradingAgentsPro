import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.limit_up_routes import router
from tradingagents import limit_up


def write_day(cache, date, zt, dt):
    daily = cache / "daily"
    daily.mkdir(parents=True, exist_ok=True)
    (daily / f"{date}.json").write_text(json.dumps({
        "date": date, "updated": f"{date} 16:30:00",
        "stats": {"max_height": max((s.get("limit_days") or 0 for s in zt), default=0)},
        "zt_pool": zt, "dt_pool": dt,
    }, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(limit_up, "cache_dir", lambda: tmp_path)
    write_day(tmp_path, "2026-12-24", [
        {"code": "600001", "name": "甲", "industry": "软件开发", "limit_days": 2},
        {"code": "600002", "name": "乙", "industry": "软件开发", "limit_days": 1},
        {"code": "600003", "name": "丙", "industry": "半导体", "limit_days": 1},
    ], [
        {"code": "000001", "name": "丁", "industry": "房地产开", "dt_days": 1},
    ])
    write_day(tmp_path, "2026-12-25", [
        {"code": "600004", "name": "戊", "industry": "半导体", "limit_days": 3},
    ], [
        {"code": "000002", "name": "己", "industry": "房地产开", "dt_days": 2},
        {"code": "000003", "name": "庚", "industry": "房地产开", "dt_days": 1},
    ])
    write_day(tmp_path, "2026-12-28", [
        {"code": "600005", "name": "辛", "industry": "银行Ⅱ", "limit_days": 1},
    ], [])
    return tmp_path


def test_range_overview_returns_daily_pools_counts_and_industry_breakdown(cache):
    result = limit_up.range_overview("2026-12-24", "2026-12-25")
    assert result["count"] == 2
    assert [day["date"] for day in result["days"]] == ["2026-12-24", "2026-12-25"]
    first, second = result["days"]
    assert (first["zt_count"], first["dt_count"]) == (3, 1)
    assert (second["zt_count"], second["dt_count"]) == (1, 2)
    assert first["zt_industries"] == [
        {"industry": "软件开发", "count": 2, "stocks": ["甲", "乙"]},
        {"industry": "半导体", "count": 1, "stocks": ["丙"]},
    ]
    assert second["dt_industries"] == [
        {"industry": "房地产开", "count": 2, "stocks": ["己", "庚"]},
    ]
    assert first["max_height"] == 2
    assert second["zt_pool"][0]["name"] == "戊"


def test_range_overview_defaults_to_all_dates_and_validates_input(cache):
    assert limit_up.range_overview()["count"] == 3
    assert limit_up.range_overview(end="2026-12-24")["days"][0]["date"] == "2026-12-24"
    with pytest.raises(ValueError):
        limit_up.range_overview("2026-12-25", "2026-12-24")
    with pytest.raises(ValueError):
        limit_up.range_overview("2026/12/24", "2026-12-25")


def test_range_api_returns_daily_data_and_400_on_bad_range(cache):
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    response = client.get("/v1/limit-up/range", params={"start": "2026-12-24", "end": "2026-12-25"})
    assert response.status_code == 200
    assert response.json()["days"][0]["zt_count"] == 3
    assert client.get("/v1/limit-up/range", params={"start": "bad", "end": "2026-12-25"}).status_code == 400
    assert client.get("/v1/limit-up/range", params={"start": "2026-12-25", "end": "2026-12-24"}).status_code == 400
