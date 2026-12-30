import json

import pandas as pd
import pytest

from tradingagents.xu import service
from tradingagents.xu.sector_index import _payload_from_analysis, period_return


@pytest.mark.parametrize("days", [30, 60, 90, 120])
def test_period_return_uses_trading_day_intervals(days):
    closes = list(range(100, 100 + days + 1))
    assert period_return(closes, days) == float(days)
    assert period_return(closes[:-1], days) is None
    assert period_return([0] + closes[1:], days) is None
    assert period_return([100] + closes[1:-1] + [float("nan")], days) is None


def test_sector_payload_has_all_new_periods():
    closes = pd.Series(range(100, 221), dtype=float)
    payload = _payload_from_analysis(
        {"members": 5}, pd.DataFrame({"close": closes}),
        pd.DataFrame({"stock": closes}), "测试行业", 260,
    )
    assert payload["pct30"] == pytest.approx((220 / 190 - 1) * 100, abs=0.005)
    assert payload["pct120"] == 120.0
    assert all(f"pct{days}" in payload for days in (30, 60, 90, 120))


def test_overview_uses_matching_legacy_rotation_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("XU_CACHE_DIR", str(tmp_path))
    overview = {
        "updated": "2026-12-27 14:00:00", "date": "2026-12-25", "top_n": 40,
        "rows": [{"industry": "测试行业", "pct5": 1}, {"industry": "无数据", "error": "不足"}],
    }
    rotation = {"updated": overview["updated"], "date": overview["date"], "series": {
        "测试行业": {"close": list(range(100, 221))},
    }}
    (tmp_path / service.OVERVIEW_CACHE).write_text(json.dumps(overview), encoding="utf-8")
    (tmp_path / service.ROTATION_CACHE).write_text(json.dumps(rotation), encoding="utf-8")
    monkeypatch.setattr(service, "_build_overview_and_rotation", lambda *args: pytest.fail("unexpected rebuild"))
    row = service.em_sectors_overview(top_n=40)["rows"][0]
    assert row["pct120"] == 120.0
    assert row["pct30"] == pytest.approx((220 / 190 - 1) * 100, abs=0.005)
    assert row["pct5"] == 1


def test_overview_rebuilds_when_legacy_caches_do_not_match(tmp_path, monkeypatch):
    monkeypatch.setenv("XU_CACHE_DIR", str(tmp_path))
    (tmp_path / service.OVERVIEW_CACHE).write_text(json.dumps({
        "updated": "old", "date": "2026-12-25", "top_n": 40, "rows": [{"industry": "测试行业"}],
    }), encoding="utf-8")
    (tmp_path / service.ROTATION_CACHE).write_text(json.dumps({
        "updated": "new", "date": "2026-12-25", "series": {"测试行业": {"close": [100, 101]}},
    }), encoding="utf-8")
    monkeypatch.setattr(service, "_build_overview_and_rotation", lambda *args: ({"rows": ["rebuilt"]}, {}))
    assert service.em_sectors_overview(top_n=40)["rows"] == ["rebuilt"]


def test_new_overview_persists_return_fields(tmp_path, monkeypatch):
    snapshot = {"date": "2026-12-25", "universe": []}
    monkeypatch.setattr(service.em_industry, "load_snapshot", lambda cache: snapshot)
    monkeypatch.setattr(service.em_industry, "industry_groups", lambda *args, **kwargs: {"测试行业": []})
    monkeypatch.setattr(service.em_industry, "ranked_industries", lambda *args, **kwargs: {})
    monkeypatch.setattr(service, "quick_group_curves", lambda *args, **kwargs: {"测试行业": {
        "close": 110, "pct5": 1, "pct20": 2, "pct30": 3,
        "pct60": 6, "pct90": 9, "pct120": 12,
    }})
    overview, _ = service._build_overview_and_rotation({}, tmp_path, 40)
    assert [overview["rows"][0][f"pct{days}"] for days in (30, 60, 90, 120)] == [3, 6, 9, 12]
    disk = json.loads((tmp_path / service.OVERVIEW_CACHE).read_text(encoding="utf-8"))
    assert disk["rows"][0]["pct120"] == 12
