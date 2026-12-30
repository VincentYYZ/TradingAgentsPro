"""联动推演：用合成日线跑真实指标，不需要网络或持仓数据库。"""
import json

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.xu_routes import router
from tradingagents.xu import plan, service
from tradingagents.xu.xu_rules import analyze


def bars(values):
    close = np.asarray(values, dtype=float)
    return pd.DataFrame({
        "date": pd.bdate_range("2025-01-01", periods=len(close)),
        "open": close, "close": close, "high": close * 1.01, "low": close * .99,
        "volume": 1000.,
    })


def test_selection_depends_on_market_and_uses_pre_breakout_box():
    frame = bars(np.r_[np.linspace(60, 100, 140), np.full(20, 100), 106])
    frame.loc[160, "open"] = 100
    r = analyze(frame)
    strong = plan.screen_stock(frame, r, True, 20)
    assert strong["signal"] and "大阳突破" in strong["reasons"][0]
    assert not plan.screen_stock(frame, r, False, 20)["signal"]
    frame.loc[160, ["open", "high", "low"]] = 106
    assert not plan.screen_stock(frame, analyze(frame), True, 20)["signal"]


def test_oversold_is_not_an_entry_or_an_excuse_to_ignore_volume():
    frame = bars(np.linspace(200, 80, 160))
    frame.loc[155:, "volume"] = 500
    row = plan.screen_stock(frame, analyze(frame), False, 30)
    assert "缩量超跌" in row["reasons"][0] and not row["signal"]
    frame.loc[155:, "volume"] = 2000
    assert not plan.screen_stock(frame, analyze(frame), False, 30)["reasons"]


def test_sector_rank_ignores_stale_prices_and_wrong_direction():
    dates = ["2025-02-21", "2025-02-24"]
    curves = {key: {"dates": dates, "close": [100, n]} for key, n in
              [("A", 110), ("B", 80), ("C", 95), ("D", None)]}
    assert [r["industry"] for r in plan.rank_sectors(curves, dates, False, 2)] == ["B", "C"]
    assert [r["industry"] for r in plan.rank_sectors(curves, dates, True, 2)] == ["A"]


def test_intraday_stop_after_entry_even_if_close_recovered():
    frame = bars(np.full(150, 100))
    frame.loc[147, "low"] = 80
    entry = str(frame.date.iat[147].date())
    pos = {"entry": entry, "cost": 100}
    assert not plan.check_holding(pos, frame, analyze(frame), {})["exit"]
    frame.loc[148, "low"] = 90
    risk = plan.check_holding(pos, frame, analyze(frame), {})
    assert risk["exit"] and risk["stop"] == 90 and risk["gain"] == 0


def test_triple_return_uses_entry_to_date_and_positive_index_only():
    frame = bars(np.r_[np.full(148, 100), 108, 109])
    r = analyze(frame)
    entry = str(frame.date.iat[-3].date())
    pos = {"entry": entry, "cost": 100}
    for end, expected in [(103, True), (104, False), (99, False), (100, False)]:
        benchmark = {entry: 100, str(frame.date.iat[-2].date()): 103, r["asof"]: end}
        assert plan.check_holding(pos, frame, r, benchmark)["exit"] == expected
    frame.loc[149, ["high", "low"]] = 109
    assert not plan.check_holding(pos, frame, r, {entry: 100, r["asof"]: 103})["exit"]


def test_budget_simultaneously_limits_stock_sector_and_total():
    stocks = [{"code": str(i), "industry": industry, "veto": None, "signal": True, "reasons": ["过趋势"]}
              for i, industry in enumerate("AABBC")]
    held = [{"code": "H", "industry": "A", "weight": 18, "locked": False, "exit": False, "notes": []}]
    b = plan.allocate(40, held, stocks, True, 10, 25, None)
    assert [r["add"] for r in stocks] == [7, 0, 10, 5, 0]
    assert b["held"] + b["added"] == 40
    assert plan.allocate(100, [], stocks, False, 10, 25, None)["added"] == 0
    held[0]["exit"] = True
    assert plan.allocate(100, held, stocks, True, 10, 25, None)["added"] == 0
    assert held[0]["target"] == 0


def test_locked_positions_cannot_be_assumed_sold():
    held = [{"code": str(i), "industry": "A", "weight": w, "locked": i == 0, "exit": False, "notes": []}
            for i, w in enumerate([30, 40, 20])]
    plan.allocate(60, held, [], True, 10, 25, None)
    assert [r["target"] for r in held] == [30, 20, 10]
    result = plan.allocate(0, held, [], True, 10, 25, None)
    assert result["blocked"] == 30
    assert [r["target"] for r in held] == [30, 0, 0]


def test_api_propagates_manual_ceiling_and_handles_missing_holding(tmp_path, monkeypatch):
    index = bars(np.linspace(100, 160, 161))
    stock = bars(np.r_[np.linspace(60, 100, 140), np.full(20, 100), 106])
    stock.loc[160, "open"] = 100
    dates = index.date.dt.strftime("%Y-%m-%d").tolist()
    snap = {"date": dates[-1], "universe": [{"code": "600001", "name": "A", "industry": "I", "mktcap": 50}]}
    curves = {"date": dates[-1], "series": {"I": {"dates": dates, "close": index.close.tolist()}}}
    (tmp_path / service.ROTATION_CACHE).write_text(json.dumps(curves))
    monkeypatch.setattr(service, "_cache_dir", lambda: tmp_path)
    monkeypatch.setattr(service.em_industry, "load_snapshot", lambda *a, **kw: snap)
    monkeypatch.setattr(service, "cached_kline", lambda *a, **kw: index)
    monkeypatch.setattr(service, "batch_klines", lambda *a, **kw: {"sh600001": stock} if kw["qfq"] else {})
    monkeypatch.setattr(service, "datetime", type("Clock", (), {"now": lambda tz: pd.Timestamp(dates[-1], tz=tz) + pd.Timedelta(hours=16)}))
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        def run(**kwargs):
            return client.post("/v1/xu/plan", json=kwargs)

        assert run().json()["budget"]["held"] is None
        out = run(cash_only=True, report_pct=6, ceiling=5).json()
        assert out["market"]["baseline"] == 100
        assert out["budget"]["cap"] == out["stocks"][0]["add"] == 5
        assert run(cash_only=True, report_pct=0).json()["budget"]["added"] == 0
        pos = {"code": "600002", "cost": 90, "weight": 52}
        missing = run(positions=[pos]).json()
        assert missing["holdings"][0]["locked"] and missing["budget"]["added"] == 0
        assert run(positions=[pos, pos]).status_code == 400
        assert run(positions=[pos, {**pos, "code": "600003"}]).status_code == 400
        assert run(cash_only=True, positions=[pos]).status_code == 400
        assert run(positions=[{**pos, "cost": 0}]).status_code == 422
