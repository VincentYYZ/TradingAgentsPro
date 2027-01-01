"""课程 8.1、8.4、8.6 和日报错例的离线回归。"""
import os
from datetime import datetime

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.xu_routes import router
from tradingagents.xu import datasource, digest, market, periods, plan, scan, service
from tradingagents.xu.indicators import bar_runs, dif_ge, duokong_channel, td_count
from tradingagents.xu.replay import replay
from tradingagents.xu.xu_rules import _scan_side, analyze, display_status


def bars(closes):
    close = np.asarray(closes, dtype=float)
    return pd.DataFrame({"date": pd.bdate_range("2025-01-02", periods=len(close)),
                         "open": close, "high": close + .1, "low": close - .1,
                         "close": close, "volume": 1000.})


def test_dif_comparison_is_truncated_not_tolerated():
    assert dif_ge(-1.599, -1.501)
    assert not dif_ge(-1.60, -1.59)
    assert not dif_ge(9.99, 10)
    assert dif_ge(.0801, .0806)


@pytest.mark.parametrize("side,sign", [("bottom", 1), ("top", -1)])
def test_price_and_dif_extremes_are_independent_and_same_bar_cross_completes(side, sign):
    frame = bars(20 + sign * np.array([0, -4, -3, -1, -2, -5, -3]))
    dif = sign * np.array([-1., -2., -4., -1., -2., -3., -2.])
    bar = sign * np.array([-1., -1., -1., 1., -1., -1., 1.])
    prev = _scan_side(frame.iloc[:-1], dif[:-1], bar[:-1], bar_runs(bar[:-1]), side)
    assert prev["status"] == "dunhua"
    assert prev["ref"]["ext_date"] != prev["ref"]["dif_date"]
    assert prev["fail_line"] == -4 * sign
    current = _scan_side(frame, dif, bar, bar_runs(bar), side)
    assert current["turn_date"] == current["golden_date"] == str(frame.date.iat[-1].date())
    assert current["status"] == "100" and current["correction_line"] == 20 - 5 * sign


def test_no_turn_before_price_break_and_no_zero_bar_confirmation():
    frame = bars([13, 12, 11, 10, 12, 12, 11, 9])
    dif = np.array([1, -2, -3, -4, -1, -3, -2.8, -2.7])
    bar = np.array([1, -1, -1, -1, 1, -1, -1, -1])
    r = _scan_side(frame, dif, bar, bar_runs(bar), "bottom")
    assert r["status"] == "dunhua" and r["turn_date"] is None
    bar[5:7] = 0
    assert _scan_side(frame, dif, bar, bar_runs(bar), "bottom")["status"] == "none"
    assert len(bar_runs([-1, 0, -1])) == 1


def test_reject_third_reference():
    frame = bars([15, 14, 17, 13, 12, 15, 11, 10, 13, 9, 8])
    dif = np.array([-6, -8, 1, -2, -3, 1, -2, -3, 1, -4, -5])
    assert _scan_side(frame, dif, dif, bar_runs(dif), "bottom")["status"] == "none"


@pytest.mark.parametrize("direction,sign", [("bottom", 1), ("top", -1)])
def test_nine_requires_opposite_start_and_no_second_nine(direction, sign):
    def count(values):
        return td_count(30 + sign * np.array(values), direction)

    seq = [10, 10, 10, 10, 11] + list(range(9, -10, -1))
    assert count(seq[:14]) == 9 and count(seq[:23]) == 18
    assert count(seq[1:14]) == 0
    assert count([10] * 5 + seq[5:14]) == 0
    for end in range(11, 14):
        interrupted = seq[:end] + [seq[end - 4]]
        assert count(interrupted) == 0


def test_digest_reports_real_directions_and_unknown_band(tmp_path, monkeypatch):
    unknown = duokong_channel([10]*10, [10]*10, [10]*10)
    assert unknown["position_pct"] is None and not unknown["short"]["changed"]
    data = {"sh600001": bars([10]*120 + [20]*10 + [5]),
            "sh600002": bars([10]*120 + [5]*10 + [20])}
    monkeypatch.setattr(digest, "batch_klines", lambda *a, **kw: data)
    date = data["sh600001"].date.iat[-1].date().isoformat()
    rows, _ = digest._scan_holdings(["600001", "600002"], {}, {}, service.get_config(), tmp_path, date)
    assert [r["type"] for r in rows if r["kind"] == "trend"] == ["短线翻绿、长线翻蓝", "短线翻红、长线翻粉"]


def test_volume_and_same_day_cutoff():
    frame = bars([10]*120)
    frame.loc[119, "volume"] = 3000
    day = frame.date.iat[-1].date()
    before = datetime(day.year, day.month, day.day, 15, 4, tzinfo=datasource.CN_TZ)
    assert len(datasource.completed_days(frame, before)) == 119
    r = analyze(datasource.completed_days(frame, before.replace(minute=5)))
    assert r["volume_ratio"] == 3 and r["vol_ratio_5_20"] == 1.27


def test_rebound_does_not_use_the_high_after_the_low():
    data = bars(np.r_[np.full(60, 100), np.linspace(100, 80, 30), np.linspace(80, 93, 16),
                      np.linspace(93, 77, 26), np.linspace(77, 90, 22)])
    data.loc[146, "high"] = 150
    result = analyze(data)
    box = result["rebound_box"]
    assert result["last_high"]["high"] == 150
    assert box["high"] < 100 and box["high_date"] < box["low_date"] < result["last_high"]["date"]


@pytest.mark.parametrize("event", [None, "确认"])
def test_no_simulated_entry_on_existing_or_upgraded_structure(monkeypatch, event):
    r = {"channel": {"short": {"state": "绿"}, "position_pct": .6}, "top": {"status": "none"},
         "bottom": {"status": "100", "event": event, "turn_date": "2024-12-31"}}
    monkeypatch.setattr(scan, "analyze", lambda *a: r)
    assert scan.simulate_rules(bars([10, 11, 12]), 0)["ops"] == []


def test_replay_checks_report_and_requires_exact_date(tmp_path, monkeypatch):
    folder = tmp_path / "kline"
    folder.mkdir()
    frame = bars(np.linspace(100, 90, 150))
    frame["date"] = pd.bdate_range(end="2026-10-19", periods=len(frame))
    csv = folder / "sh000001_day.csv"
    now = pd.Timestamp("2026-10-22", tz=datasource.CN_TZ)
    monkeypatch.setattr(datasource, "close_cutoff", lambda now_arg: now)
    frame.to_csv(csv, index=False)
    os.utime(csv, (now.timestamp(), now.timestamp()))
    path = tmp_path / "20261020 日报.md"
    path.write_text("没有形成日线的底部结构")
    assert replay(tmp_path, tmp_path, [], "2026-10-20")[0]["result"] == "未核验"
    frame["date"] = pd.bdate_range(end="2026-10-20", periods=len(frame))
    frame.to_csv(csv, index=False)
    os.utime(csv, (now.timestamp(), now.timestamp()))
    assert replay(tmp_path, tmp_path, [], "2026-10-20")[0]["result"] == "相符"
    path.write_text("原文已修订")
    assert replay(tmp_path, tmp_path, [], "2026-10-20")[0]["result"] == "未核验"


def test_report_excludes_conditional_and_relative_position(tmp_path):
    (tmp_path / "20261230 策略.md").write_text(
        "之前建议大家减了4成仓。如果明天突破则满仓。\n如果今天沪深300有日线结构就买。\n今天沪深300有日线结构。")
    report = service.latest_report(tmp_path)
    assert report["position"] is None and len(report["observations"]) == 1
    idx = {"name": "沪深300", "asof": "2026-12-30", "bottom_status": "70", "top_status": "idle"}
    assert market.compare_report(report, [idx])[0]["result"] == "相符"
    assert market.compare_report(report, [dict(idx, asof="2026-12-29")])[0]["result"] == "行情缺失或不同日"
    assert market._position("目前的仓位满仓，明天如果破位减四成")[0] == "满仓"
    assert market._position("目前仓位满仓。当前仓位六成仓。")[0] is None
    assert market._position("如果目前仓位满仓，明天怎么办")[0] is None


def test_weak_market_nine_without_confirmation_stays_on_watchlist():
    df = bars(np.linspace(100, 70, 150))
    r = analyze(df)
    r.update(bottom={"status": "70", "corrected": True, "rev_corrected": True}, td_bottom=9)
    assert display_status(r["bottom"]) == "dunhua"
    candidate = plan.screen_stock(df, r, False, 20)
    assert "钝化加9" in candidate["reasons"][0] and not candidate["signal"]


def test_period_review_matches_complete_sessions_and_rejects_missing_bar(tmp_path, monkeypatch):
    daily = bars(np.linspace(90, 100, 160))
    minute = bars(np.linspace(90, 100, 320))
    minute["date"] = pd.to_datetime([f"{d.date()} {s}" for d in daily.date.tail(80) for s in periods.SLOTS[60]])
    merged = periods.minute_frame(minute, daily, 120)
    assert len(merged) == 160
    assert merged.date.dt.strftime("%H:%M").tolist()[-2:] == ["11:30", "15:00"]
    assert merged.volume.iat[-1] == 2000 and merged.open.iat[-1] == minute.open.iat[-2]
    with pytest.raises(ValueError, match="缺根"):
        periods.minute_frame(minute.drop(index=250), daily, 120)

    def get(symbol, period, *a, **kw):
        if period == "day":
            assert kw["qfq"]
            return daily
        if period == "m30":
            raise RuntimeError("offline")
        return minute

    monkeypatch.setattr(periods, "cached_kline", get)
    monkeypatch.setattr(service, "_cache_dir", lambda: tmp_path)
    monkeypatch.setattr(service, "_memo", lambda k, fn, **kw: fn())
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        rows = client.get("/v1/xu/periods/002594").json()["rows"]
        assert rows[1]["bars"] == 160 and rows[2]["asof"].endswith("15:00")
        assert rows[3]["error"]
        assert client.get("/v1/xu/periods/bad").status_code == 400
