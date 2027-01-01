from datetime import date, datetime
import json
import os

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pandas as pd
import pytest

from api.xu_routes import router
from tradingagents.xu import portfolio_screen as screen


@pytest.fixture
def api(tmp_path, monkeypatch):
    now = datetime(2026, 12, 30, 18, tzinfo=screen.CN_TZ)
    monkeypatch.setattr(screen, "_cache_dir", lambda: tmp_path)
    cutoff = screen.close_cutoff
    monkeypatch.setattr(screen, "close_cutoff", lambda dt=None: cutoff(dt or now))
    monkeypatch.setattr(screen, "saved_portfolio", lambda: {"tokens": ["600001", "600002", "600003", "600004"]})
    monkeypatch.setattr(screen, "_model_plan", lambda *a: pytest.fail("unexpected model fallback"))
    (tmp_path / "sw_industry.json").write_text(json.dumps({"industries": {
        "600001": "电子", "600002": "汽车", "600003": "电子", "600004": "电子",
    }}))
    (tmp_path / "stock_list.csv").write_text("code,name\n600001,样本甲\n600002,样本乙\n")
    folder = tmp_path / "kline"
    folder.mkdir()
    dates = pd.bdate_range(end="2026-12-30", periods=80)
    close = [100] * 78 + [92, 90]
    frame = pd.DataFrame({"date": dates, "close": close, "open": close, "high": close, "low": close, "volume": 100})
    for name, source in [("sh000001_day", frame), ("sh600001_qfqday", frame),
                         ("sh600002_qfqday", frame), ("sh600003_qfqday", frame.iloc[:-1]),
                         ("sh600004_day", frame)]:
        path = folder / f"{name}.csv"
        source.to_csv(path, index=False)
        os.utime(path, (now.timestamp(), now.timestamp()))
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_filters_holdings_and_distinguishes_interval_event_from_current_state(api, monkeypatch):
    visited = []

    def indicators(frame):
        day = frame.date.iat[-1].date().isoformat()
        visited.append(day)
        formed = day == "2026-12-29"
        return {"bottom": {"status": "70" if formed else "invalid", "event": "形成" if formed else None,
                           "turn_date": day if formed else None},
                "top": {"status": "none", "event": None}, "close": float(frame.close.iat[-1]),
                "pct": 0, "dif": -.5, "td_text": "—", "trend_state": "蓝+绿"}

    monkeypatch.setattr(screen, "analyze", indicators)
    response = api.post("/v1/xu/portfolio/screen", json={
        "prompt": "选出电子板块2026年12月28日至2026年12月30日跌幅至少10%，并且形成底部结构的股票",
    })
    assert response.status_code == 200, response.text
    result = response.json()
    assert [r["code"] for r in result["rows"]] == ["600001"]
    row = result["rows"][0]
    assert row["name"] == "样本甲" and row["interval_pct"] == -10
    assert row["bottom_status"] == "invalid"
    assert row["evidence"] == [{"side": "bottom", "date": "2026-12-29", "status": "70"}]
    assert set(visited) == {"2026-12-28", "2026-12-29", "2026-12-30"}
    assert {r["code"] for r in result["skipped"]} == {"600003", "600004"}

    for change in ({"decline_op": "gt"}, {"structure": "active"}):
        response = api.post("/v1/xu/portfolio/screen/run", json={
            "plan": {**result["plan"], **change}, "tokens": ["样本甲"],
        })
        assert response.status_code == 200 and response.json()["rows"] == []


def test_model_plans_need_review_and_cannot_expand_scope(api, monkeypatch):
    monkeypatch.setattr(screen, "_model_plan", lambda *a: screen.ScreenPlan(industry="电子", structure="formed"))
    prompt = "想看看电子里面产生技术形态机会的票"
    response = api.post("/v1/xu/portfolio/screen", json={"prompt": prompt, "tokens": ["600003"]})
    assert response.json()["status"] == "review" and "rows" not in response.json()
    plan = response.json()["plan"]
    response = api.post("/v1/xu/portfolio/screen/run", json={"plan": plan, "tokens": ["600003"]})
    assert response.json()["rows"] == []
    assert [r["code"] for r in response.json()["skipped"]] == ["600003"]
    assert api.post("/v1/xu/portfolio/screen/run", json={"plan": {**plan, "url": "/other"}}).status_code == 422


def test_does_not_treat_future_or_intraday_data_as_confirmed(api, tmp_path):
    future = api.post("/v1/xu/portfolio/screen", json={"prompt": "选出2026-12-31形成结构的股票"})
    assert future.status_code == 400
    bar = tmp_path / "kline" / "sh600001_qfqday.csv"
    intraday = datetime(2026, 12, 30, 14, tzinfo=screen.CN_TZ).timestamp()
    os.utime(bar, (intraday, intraday))
    result = api.post("/v1/xu/portfolio/screen", json={
        "prompt": "选出电子板块最近收盘形成结构的股票", "tokens": ["600001"],
    }).json()
    assert result["rows"] == []
    assert "缺少截止交易日" in result["skipped"][0]["reason"]


def test_parser_does_not_silently_drop_extra_conditions():
    catalog = {"sw": {"汽车", "电子"}, "em": set()}
    cutoff = date(2026, 12, 30)
    assert screen._direct_plan("选出汽车或电子中形成结构的股票", catalog, cutoff) is None
    assert screen._direct_plan("选出电子形成底部结构并且放量的股票", catalog, cutoff) is None
    assert screen._direct_plan("选出电子未形成结构的股票", catalog, cutoff) is None
    with pytest.raises(ValueError, match="至少两个交易日"):
        screen._direct_plan("选出电子板块跌幅超过5%的股票", catalog, cutoff)
