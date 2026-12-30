import csv
import os
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from tradingagents.xu import em_industry, service, volume_streak


TZ = ZoneInfo("Asia/Shanghai")
TRADING_DATES = [
    date(2026, 12, day) for day in (18, 21, 22, 23, 24, 25, 28, 29, 30, 31)
]
DAYS = [day.isoformat() for day in TRADING_DATES[1:6]]
SNAPSHOT = {"date": "2026-12-25", "updated": "2026-12-25 16:00:00"}
SUNDAY = datetime(2026, 12, 27, 12, tzinfo=TZ)


@pytest.fixture(autouse=True)
def calendar(monkeypatch):
    monkeypatch.setattr(volume_streak.trade_calendar, "_load_cn_trade_dates",
                        lambda: (TRADING_DATES, set(TRADING_DATES)))


def holdings(count):
    return [{"code": f"600{i:03}", "name": f"股票{i}", "market": "上交所主板"}
            for i in range(count)]


def write_kline(cache_dir, code, daily):
    kdir = cache_dir / "kline"
    kdir.mkdir(exist_ok=True)
    fp = kdir / f"sh{code}_day.csv"
    with fp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "volume"])
        writer.writerows(daily)
    return fp


def test_five_day_intersection_ranks_each_day_and_breaks_ties_by_code(tmp_path):
    held = holdings(12)
    for i, h in enumerate(held):
        # Equal volume for the first two stocks exercises the code tie-break.
        volume = 100 if i < 2 else 100 - i
        rows = [(day, 1 if i == 0 and day == DAYS[2] else volume) for day in DAYS]
        write_kline(tmp_path, h["code"], rows)
    result = volume_streak.industry_volume_streak(held, tmp_path, SNAPSHOT, SUNDAY)
    assert result["dates"] == DAYS
    assert result["warning"] == ""
    assert [item["code"] for item in result["items"]] == [h["code"] for h in held[1:10]]
    assert [d["rank"] for d in result["items"][0]["daily_volume_ranks"]] == [2, 2, 1, 2, 2]
    assert all(d["missing"] == 0 for d in result["coverage"])


def test_missing_daily_bar_yields_conservative_ranks_and_warning(tmp_path):
    held = holdings(12)
    for i, h in enumerate(held):
        if i == 11:
            continue
        write_kline(tmp_path, h["code"], [(day, 100 - i) for day in DAYS])
    result = volume_streak.industry_volume_streak(held, tmp_path, SNAPSHOT, SUNDAY)
    # The unknown stock might rank first, so known rank 10 is not a certain top 10.
    assert [item["code"] for item in result["items"]] == [h["code"] for h in held[:9]]
    assert result["items"][0]["daily_volume_ranks"][0]["rank_max"] == 2
    assert all(day["missing"] == 1 for day in result["coverage"])
    assert "可能漏选" in result["warning"]


def test_zero_volume_is_not_ranked_and_intraday_cache_is_unknown(tmp_path):
    held = holdings(2)
    write_kline(tmp_path, held[0]["code"], [(day, 0 if day == DAYS[1] else 100) for day in DAYS])
    last_file = write_kline(tmp_path, held[1]["code"], [(day, 50) for day in DAYS])
    intraday = datetime(2026, 12, 25, 14, 30, tzinfo=TZ).timestamp()
    os.utime(last_file, (intraday, intraday))
    result = volume_streak.industry_volume_streak(held, tmp_path, SNAPSHOT, SUNDAY)
    assert result["items"] == []
    assert result["coverage"][1]["missing"] == 0
    assert result["coverage"][-1]["missing"] == 1


def test_intraday_and_preclose_snapshot_do_not_use_current_day(tmp_path):
    monday_snapshot = {"date": "2026-12-28", "updated": "2026-12-28 14:00:00"}
    during = volume_streak.industry_volume_streak(
        [], tmp_path, monday_snapshot, datetime(2026, 12, 28, 14, 30, tzinfo=TZ))
    assert during["dates"] == DAYS
    assert during["warning"] == ""
    after = volume_streak.industry_volume_streak(
        [], tmp_path, monday_snapshot, datetime(2026, 12, 28, 16, tzinfo=TZ))
    assert after["dates"] == DAYS
    assert "2026-12-28" in after["warning"]


def test_window_uses_trading_calendar_not_calendar_days(tmp_path, monkeypatch):
    holiday_calendar = [d for d in TRADING_DATES if d != date(2026, 12, 24)]
    monkeypatch.setattr(volume_streak.trade_calendar, "_load_cn_trade_dates",
                        lambda: (holiday_calendar, set(holiday_calendar)))
    result = volume_streak.industry_volume_streak([], tmp_path, SNAPSHOT, SUNDAY)
    assert result["dates"] == ["2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23", "2026-12-25"]


def test_missing_calendar_or_bad_snapshot_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(volume_streak.trade_calendar, "_load_cn_trade_dates", lambda: ([], set()))
    result = volume_streak.industry_volume_streak([], tmp_path, SNAPSHOT, SUNDAY)
    assert result["items"] == []
    assert "交易日历" in result["error"]


def test_service_passes_only_main_board_holdings_and_adds_indicator(tmp_path, monkeypatch):
    codes = [f"600{i:03}" for i in range(23)]
    metadata = {code: {"industry": "测试", "market": "上交所主板"} for code in codes}
    metadata.update({
        "300001": {"industry": "测试", "market": "深交所创业板"},
        "688001": {"industry": "测试", "market": "上交所科创板"},
        "600099": {"industry": "其他", "market": "上交所主板"},
    })
    snap = {"universe": [
        {"code": code, "name": code, "volume": i, "mktcap": i}
        for i, code in enumerate(codes)
    ], "all_industry": metadata}
    monkeypatch.setattr(service, "_cache_dir", lambda: tmp_path)
    monkeypatch.setattr(service, "saved_portfolio", lambda: {
        "tokens": codes + ["300001", "688001", "600099"],
    })
    monkeypatch.setattr(em_industry, "load_snapshot", lambda _: snap)
    monkeypatch.setattr(em_industry, "industry_stocks", lambda *args, **kwargs: {"stocks": []})
    monkeypatch.setattr(service.limit_up_stats, "get_day", lambda: None)
    monkeypatch.setattr(service, "_stock_payload", lambda *args, **kwargs: {"asof": "2026-12-25"})

    def streak(held, cache, snapshot):
        assert {h["code"] for h in held} == set(codes)
        return {"dates": DAYS, "coverage": [], "items": [{**held[0], "daily_volume_ranks": []}]}

    monkeypatch.setattr(volume_streak, "industry_volume_streak", streak)
    result = service.em_industry_stocks("测试")
    assert codes[0] not in {h["code"] for h in result["leaders"]["volume_list"]}
    assert result["volume_streak"]["items"][0]["indicator"]["asof"] == "2026-12-25"
