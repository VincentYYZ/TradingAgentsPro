import json
import sys
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import factor_live
from scripts.factor_intraday import (
    SHANGHAI,
    analyze_intraday,
    load_minute_bars,
    normalize_symbol,
)
from scripts.factor_model_service import app


def _sample_bars():
    # Two days, 4 x 60m bars per day = 8 bars
    return [
        {"day": "2026-11-27 10:30:00", "open": "70.00", "high": "71.50", "low": "69.50", "close": "71.00", "volume": "10000000", "amount": "705000000"},
        {"day": "2026-11-27 11:30:00", "open": "71.00", "high": "72.00", "low": "70.80", "close": "71.80", "volume": "6000000", "amount": "429000000"},
        {"day": "2026-11-27 14:00:00", "open": "71.80", "high": "72.20", "low": "71.20", "close": "71.50", "volume": "5000000", "amount": "358000000"},
        {"day": "2026-11-27 15:00:00", "open": "71.50", "high": "76.05", "low": "71.40", "close": "76.05", "volume": "20000000", "amount": "1480000000"},
        {"day": "2026-11-30 10:30:00", "open": "76.50", "high": "77.97", "low": "75.90", "close": "77.23", "volume": "21467058", "amount": "1654396081.5"},
        {"day": "2026-11-30 11:30:00", "open": "77.23", "high": "79.28", "low": "76.77", "close": "79.25", "volume": "7968032", "amount": "621750390.4"},
        {"day": "2026-11-30 14:00:00", "open": "79.25", "high": "80.32", "low": "78.60", "close": "79.00", "volume": "9335702", "amount": "740622886.9"},
        {"day": "2026-11-30 15:00:00", "open": "78.94", "high": "80.00", "low": "78.88", "close": "79.73", "volume": "8203825", "amount": "653673579.8"},
    ]


def test_normalize_symbol():
    assert normalize_symbol("603019") == "sh603019"
    assert normalize_symbol("002475") == "sz002475"
    assert normalize_symbol("300502") == "sz300502"
    assert normalize_symbol("688041") == "sh688041"
    assert normalize_symbol("sugon") == "sh603019"
    assert normalize_symbol("SZ002594") == "sz002594"
    with pytest.raises(ValueError):
        normalize_symbol("badcode")


def test_analyze_intraday_preserves_prev_close_across_slice():
    bars = _sample_bars()
    res = analyze_intraday(bars, "sh603019", 60, start_date="2026-11-30", end_date="2026-11-30")
    assert res["name"] == "中科曙光"
    assert len(res["bars"]) == 4
    first = res["bars"][0]
    # 77.23 vs prior bar close 76.05 -> +1.55%
    assert first["prev_close"] == 76.05
    assert first["change_pct"] == pytest.approx((77.23 / 76.05 - 1) * 100, abs=0.02)
    assert first["volume_wan_lots"] == pytest.approx(21.47, abs=0.01)
    assert first["volume_lots"] == pytest.approx(214671, abs=1)
    assert first["vwap"] == pytest.approx(1654396081.5 / 21467058, abs=0.01)
    assert res["summary"]["bar_count"] == 4
    assert res["summary"]["trading_days"] == 1
    assert res["summary"]["max_volume_bar"]["time"] == "2026-11-30 10:30"
    assert len(res["slot_summary"]) == 4
    assert len(res["summary"]["quadrants"]) == 4
    json.dumps(res, allow_nan=False)


def test_analyze_intraday_handles_empty_and_truncated_ranges():
    bars = _sample_bars()
    empty = analyze_intraday(bars, "sh603019", 60, start_date="2026-12-05", end_date="2026-12-10")
    assert empty["bars"] == []
    assert empty["summary"] is None
    assert "无可用数据" in empty["warning"]

    trunc = analyze_intraday(bars, "sh603019", 5, start_date="2026-11-01", end_date="2026-11-30")
    assert len(trunc["bars"]) == 8
    assert "早于可用范围" in trunc["warning"]


def test_load_minute_bars_cache_and_fallback(tmp_path):
    calls = []
    bars = _sample_bars()
    now = datetime(2026, 11, 30, 16, 0, tzinfo=SHANGHAI)

    def fetcher(sym, sc):
        calls.append((sym, sc))
        return bars

    got, meta = load_minute_bars("sh603019", 60, cache_dir=tmp_path, fetcher=fetcher, clock=lambda: now)
    assert len(got) == 8 and meta["source"] == "sina"
    assert len(calls) == 1

    # Second call uses cache
    got2, meta2 = load_minute_bars("sh603019", 60, cache_dir=tmp_path, fetcher=fetcher, clock=lambda: now)
    assert len(got2) == 8 and meta2["source"] == "cache"
    assert len(calls) == 1

    # Force refresh fails -> graceful fallback to cached snapshot
    def failing(sym, sc):
        raise RuntimeError("network down")

    got3, meta3 = load_minute_bars("sh603019", 60, cache_dir=tmp_path, force=True, fetcher=failing, clock=lambda: now)
    assert len(got3) == 8 and meta3["source"] == "cache_fallback"
    assert "缓存快照" in meta3["warning"]


def test_intraday_route_validation_and_response(monkeypatch):
    bars = _sample_bars()
    monkeypatch.setattr(
        factor_live,
        "load_minute_bars",
        lambda symbol, scale, force=False: (bars, {"source": "mock", "fetched_at": "2026-11-30T15:05:00+08:00", "warning": None}),
    )
    client = TestClient(app)
    assert client.get("/api/intraday/kline?target=sh603019&scale=7").status_code == 422
    assert client.get("/api/intraday/kline?target=invalid&scale=60").status_code == 422
    resp = client.get("/api/intraday/kline?target=002475&scale=60&start=2026-11-27&end=2026-11-30")
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store"
    payload = resp.json()
    assert payload["symbol"] == "sz002475"
    assert payload["name"] == "立讯精密"
    assert len(payload["bars"]) == 8


def test_daily_and_120m_scales():
    daily_bars = [
        {"day": "2026-10-30", "open": "70.00", "high": "71.00", "low": "69.00", "close": "70.50", "volume": "20000000"},
        {"day": "2026-11-27", "open": "70.50", "high": "76.05", "low": "69.50", "close": "76.05", "volume": "41016402"},
        {"day": "2026-11-30", "open": "76.50", "high": "80.32", "low": "75.90", "close": "79.73", "volume": "46981586"},
    ]
    res_d = analyze_intraday(daily_bars, "sh603019", 240, start_date="2026-11-01", end_date="2026-11-30")
    assert res_d["scale_label"] == "日线"
    assert len(res_d["bars"]) == 2
    assert res_d["bars"][0]["time"] == "2026-11-27"
    assert res_d["bars"][0]["prev_close"] == 70.50
    assert res_d["bars"][0]["amount_yi"] is None
    assert [s["slot"] for s in res_d["slot_summary"]] == ["2026-11"]
    json.dumps(res_d, allow_nan=False)

    bars_120 = [
        {"day": "2026-11-30 11:30:00", "open": "76.50", "high": "79.28", "low": "75.90", "close": "79.25", "volume": "29435090", "amount": "2276146471"},
        {"day": "2026-11-30 15:00:00", "open": "79.25", "high": "80.32", "low": "78.60", "close": "79.73", "volume": "17539527", "amount": "1394296466"},
    ]
    res_120 = analyze_intraday(bars_120, "sh603019", 120)
    assert res_120["scale_label"] == "120分钟"
    assert [s["slot"] for s in res_120["slot_summary"]] == ["11:30", "15:00"]
    assert res_120["summary"]["total_volume_wan_lots"] == pytest.approx(46.97, abs=0.01)


def test_rolling_5d_same_slot_volume_ratio():
    # 6 trading days of 30m bars with two slots per day: 10:00 (high) and 14:30 (low)
    days = ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30"]
    bars = []
    for idx, d in enumerate(days):
        v_morning = 10_000_000 if idx < 5 else 20_000_000  # day 6 is 2.0x prior 5d 10:00 mean
        v_afternoon = 2_000_000 if idx < 5 else 4_000_000  # day 6 is 2.0x prior 5d 14:30 mean
        bars.append({"day": f"{d} 10:00:00", "open": "10", "high": "10.5", "low": "9.9", "close": "10.4", "volume": str(v_morning), "amount": "100000000"})
        bars.append({"day": f"{d} 14:30:00", "open": "10.4", "high": "10.6", "low": "10.3", "close": "10.5", "volume": str(v_afternoon), "amount": "40000000"})
    # Slice only the last day — must still find prior 5 days from full series
    res = analyze_intraday(bars, "sh603019", 30, start_date="2026-11-30", end_date="2026-11-30")
    assert len(res["bars"]) == 2
    b_am, b_pm = res["bars"]
    assert b_am["vol_ratio_5d"] == pytest.approx(2.0, abs=0.01)
    assert b_am["slot_ma5_wan_lots"] == pytest.approx(10.0, abs=0.01)
    assert b_pm["vol_ratio_5d"] == pytest.approx(2.0, abs=0.01)
    assert b_pm["slot_ma5_wan_lots"] == pytest.approx(2.0, abs=0.01)

    # Daily (240): 6 trading days -> 6th day compares to prior 5 days' mean
    daily = [
        {"day": d, "open": "10", "high": "10.5", "low": "9.9", "close": "10.4", "volume": str(5_000_000 if i < 5 else 15_000_000)}
        for i, d in enumerate(days)
    ]
    res_d = analyze_intraday(daily, "sh603019", 240, start_date="2026-11-30", end_date="2026-11-30")
    assert res_d["bars"][0]["vol_ratio_5d"] == pytest.approx(3.0, abs=0.01)
    assert res_d["bars"][0]["slot_ma5_wan_lots"] == pytest.approx(5.0, abs=0.01)


def test_index_symbols_hide_stock_vwap():
    bars = [
        {"day": "2026-11-30 14:00:00", "open": "3658.49", "high": "3671.34", "low": "3637.27", "close": "3646.38", "volume": "11600462300", "amount": "195479207936"},
        {"day": "2026-11-30 15:00:00", "open": "3646.56", "high": "3674.49", "low": "3646.49", "close": "3674.49", "volume": "13140611900", "amount": "207736930304"},
    ]
    for code, expected_name in [("sh000001", "上证指数"), ("sz399001", "深证成指"), ("sz399006", "创业板指")]:
        res = analyze_intraday(bars, code, 60)
        assert res["name"] == expected_name
        assert res["is_index"] is True
        assert res["bars"][0]["vwap"] is None
        assert res["bars"][0]["amount_yi"] == pytest.approx(1954.792, abs=0.01)


def test_custom_targets_crud_and_snapshot(tmp_path, monkeypatch):
    import pandas as pd

    monkeypatch.setattr(factor_live, "CUSTOM_TARGETS_FILE", tmp_path / "custom.json")
    monkeypatch.setattr(
        factor_live,
        "fetch_quotes",
        lambda syms: {
            s: {"name": "江化微", "price": 30.36, "prev_close": 28.85, "time": "20261130150000", "volume": 100}
            for s in syms
        },
    )
    monkeypatch.setattr(
        factor_live,
        "fetch_kline",
        lambda s, p, c: pd.DataFrame([
            {"date": "2026-11-27", "open": 28.0, "close": 28.85, "high": 29.0, "low": 27.8, "volume": 1000},
            {"date": "2026-11-30", "open": 29.0, "close": 30.36, "high": 31.69, "low": 28.88, "volume": 2000},
        ]),
    )
    client = TestClient(app)
    assert client.get("/api/dashboard/custom-targets").json() == {"stocks": []}
    # Index is rejected from custom stock list
    assert client.post("/api/dashboard/custom-targets", json={"code": "sh000001"}).status_code == 422
    # Add 603078 -> persists and resolves name
    r = client.post("/api/dashboard/custom-targets", json={"code": "603078"})
    assert r.status_code == 200
    body = r.json()
    assert body["stock"]["target"] == "sh603078"
    assert body["stock"]["name"] == "江化微"
    assert len(client.get("/api/dashboard/custom-targets").json()["stocks"]) == 1

    # Custom snapshot + refresh
    snap = client.get("/api/dashboard/custom-snapshot?target=sh603078")
    assert snap.status_code == 200
    sd = snap.json()
    assert sd["has_model"] is False
    assert sd["target"]["name"] == "江化微"
    assert sd["live"]["actual_price"] == pytest.approx(30.36)
    assert len(sd["history"]["points"]) == 2

    ref = client.post("/api/dashboard/custom-refresh", json={"target": "603078"})
    assert ref.status_code == 200 and ref.json()["live"]["refresh_ok"] is True

    # Delete removes it
    d = client.delete("/api/dashboard/custom-targets/sh603078")
    assert d.status_code == 200 and d.json()["stocks"] == []


def test_search_and_add_by_name(tmp_path, monkeypatch):
    import pandas as pd

    monkeypatch.setattr(factor_live, "CUSTOM_TARGETS_FILE", tmp_path / "custom.json")
    stock_list = tmp_path / "stock_list.csv"
    pd.DataFrame([
        {"code": "603078", "name": "江化微"},
        {"code": "300502", "name": "新易盛"},
        {"code": "603019", "name": "中科曙光"},
        {"code": "300138", "name": "晨光生物"},
        {"code": "603899", "name": "晨光股份"},
    ]).to_csv(stock_list, index=False)
    monkeypatch.setattr(factor_live, "STOCK_LIST_FILE", stock_list)
    monkeypatch.setattr(factor_live, "_stock_list_cache", {"mtime": None, "rows": []})
    monkeypatch.setattr(factor_live, "fetch_tencent_suggest", lambda q, timeout=8: [])
    monkeypatch.setattr(
        factor_live, "fetch_quotes",
        lambda syms: {s: {"name": "新易盛", "price": 240.4, "prev_close": 226.84,
                          "time": "20261201150000", "volume": 10} for s in syms},
    )
    monkeypatch.setattr(
        factor_live, "fetch_kline",
        lambda s, p, c: pd.DataFrame([
            {"date": "2026-11-28", "open": 1, "close": 1, "high": 1, "low": 1, "volume": 1},
            {"date": "2026-12-01", "open": 1, "close": 1, "high": 1, "low": 1, "volume": 1},
        ]),
    )
    client = TestClient(app)

    # 精确名称 -> 直接命中
    r = client.get("/api/dashboard/stock-search?q=江化微")
    assert r.status_code == 200
    assert [x["target"] for x in r.json()["results"]] == ["sh603078"]
    # 简称/前缀 -> 多个候选
    r = client.get("/api/dashboard/stock-search?q=晨光")
    names = {x["name"] for x in r.json()["results"]}
    assert {"晨光生物", "晨光股份"} <= names

    # 只填名称即可添加
    r = client.post("/api/dashboard/custom-targets", json={"name": "江化微"})
    assert r.status_code == 200
    assert r.json()["stock"] == {"key": "sh603078", "target": "sh603078", "name": "江化微",
                                 "factor_count": 0, "custom": True}

    # 名称有歧义 -> 409 + 候选
    r = client.post("/api/dashboard/custom-targets", json={"name": "晨光"})
    assert r.status_code == 409
    assert len(r.json()["candidates"]) >= 2

    # 名称不存在 -> 422
    assert client.post("/api/dashboard/custom-targets", json={"name": "不存在的股票"}).status_code == 422


def test_index_labels_for_new_indices():
    from scripts.factor_intraday import INDEX_LABELS, symbol_label
    assert INDEX_LABELS["sh000688"] == "科创50"
    assert INDEX_LABELS["sh000300"] == "沪深300"
    assert INDEX_LABELS["sh000016"] == "上证50"
    assert INDEX_LABELS["sh000852"] == "中证1000"
    assert INDEX_LABELS["sz399317"] == "全A（国证A指）"
    assert symbol_label("sh000016") == "上证50"
    bars = [{"day": "2026-12-01 10:30:00", "open": "2800", "high": "2850", "low": "2790",
             "close": "2840", "volume": "1000000", "amount": "2800000000"}]
    res = analyze_intraday(bars, "sh000016", 60)
    assert res["name"] == "上证50" and res["is_index"] is True


def test_stale_data_raises_warning():
    # 新浪对部分中证指数（如 sh000985 中证全指）分钟线停留在 2016 年，必须给出过期警示
    bars = [{"day": "2016-06-13 15:00:00", "open": "4497.6", "high": "4508.2", "low": "4400.9",
             "close": "4400.9", "volume": "14506183100", "amount": "0"}]
    res = analyze_intraday(bars, "sh000985", 60)
    assert "已停止更新" in res["warning"]
    assert "2016-06-13" in res["warning"]


def test_fresh_index_data_has_no_stale_warning():
    import pandas as pd
    today = pd.Timestamp.now().strftime("%Y-%m-%d")
    bars = [{"day": f"{today} 15:00:00", "open": "5960", "high": "5980", "low": "5950",
             "close": "5966", "volume": "1000000", "amount": "3000000000"}]
    res = analyze_intraday(bars, "sz399317", 60)
    assert not (res["warning"] or "").count("已停止更新")
    assert res["name"] == "全A（国证A指）"


def test_daily_without_amount_warns():
    import pandas as pd
    today = pd.Timestamp.now().strftime("%Y-%m-%d")
    bars = [{"day": today, "open": "79", "high": "83", "low": "78", "close": "82", "volume": "21305000"}]
    res = analyze_intraday(bars, "sh603019", 240)
    assert "未返回成交额" in res["warning"]
    assert res["bars"][0]["amount_yi"] is None


def test_previous_five_days_same_slot_amounts():
    days = ["2026-11-25", "2026-11-26", "2026-11-27", "2026-11-28", "2026-12-01", "2026-12-02"]
    bars = []
    for i, d in enumerate(days):
        for slot in ("10:00:00", "14:30:00"):
            amt = (i + 1) * 100_000_000  # 1亿, 2亿, ... 6亿
            bars.append({"day": f"{d} {slot}", "open": "10", "high": "10.5", "low": "9.9",
                         "close": "10.2", "volume": "1000000", "amount": str(amt)})
    res = analyze_intraday(bars, "sh603019", 30, start_date="2026-12-02", end_date="2026-12-02")
    bar = res["bars"][0]
    assert len(bar["prev_days"]) == 5
    # 12-02 的前5个交易日依次为 12-01(5亿)、11-28(4亿)、11-27(3亿)、11-26(2亿)、11-25(1亿)
    assert [d["date"] for d in bar["prev_days"]] == [
        "2026-12-01", "2026-11-28", "2026-11-27", "2026-11-26", "2026-11-25"]
    assert [d["amount_yi"] for d in bar["prev_days"]] == pytest.approx([5.0, 4.0, 3.0, 2.0, 1.0])
    # 每个时段各自独立：14:30 同样是同一时刻的前5日
    pm = res["bars"][1]
    assert [d["amount_yi"] for d in pm["prev_days"]] == pytest.approx([5.0, 4.0, 3.0, 2.0, 1.0])

    # 历史不足5日时，缺失位置为 None 而不是编造
    early = analyze_intraday(bars, "sh603019", 30, start_date="2026-11-26", end_date="2026-11-26")
    prev = early["bars"][0]["prev_days"]
    assert prev[0]["amount_yi"] == pytest.approx(1.0)
    assert prev[1]["amount_yi"] is None and prev[1]["date"] is None


def test_amount_vs_previous_day_same_slot():
    days = ["2026-11-27", "2026-11-28", "2026-12-01"]
    bars = []
    for i, d in enumerate(days):
        for slot, base in (("10:00:00", 100_000_000), ("14:30:00", 40_000_000)):
            amt = base * (i + 1)  # 1x, 2x, 3x of first day
            bars.append({"day": f"{d} {slot}", "open": "10", "high": "10.5", "low": "9.9",
                         "close": "10.2", "volume": "1000000", "amount": str(amt)})
    res = analyze_intraday(bars, "sh603019", 30, start_date="2026-12-01", end_date="2026-12-01")
    assert len(res["bars"]) == 2
    am, pm = res["bars"]
    # 第三天相对第二天：3x / 2x = 1.5
    assert am["amount_ratio_prev_day"] == pytest.approx(1.5, abs=0.01)
    assert pm["amount_ratio_prev_day"] == pytest.approx(1.5, abs=0.01)
    assert am["prev_day_amount_yi"] == pytest.approx(2.0, abs=0.01)
    assert pm["prev_day_amount_yi"] == pytest.approx(0.8, abs=0.01)
    # 首日没有前一天
    full = analyze_intraday(bars, "sh603019", 30, start_date="2026-11-27", end_date="2026-11-27")
    assert full["bars"][0]["amount_ratio_prev_day"] is None

    # 日线：与前一个交易日全天成交额对比
    daily = [
        {"day": "2026-11-28", "open": "10", "high": "10.5", "low": "9.9", "close": "10.2",
         "volume": "1000000", "amount": "200000000"},
        {"day": "2026-12-01", "open": "10.2", "high": "10.8", "low": "10.0", "close": "10.5",
         "volume": "1500000", "amount": "500000000"},
    ]
    d = analyze_intraday(daily, "sh603019", 240)
    assert d["bars"][-1]["amount_ratio_prev_day"] == pytest.approx(2.5, abs=0.01)
    assert d["bars"][-1]["prev_day_amount_yi"] == pytest.approx(2.0, abs=0.01)


def test_quan_a_uses_amount_as_volume_basis():
    days = ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30"]
    bars = []
    for i, d in enumerate(days):
        # 成交量恒定，成交额逐日翻倍：全A应以成交额为准，其余标的以成交量为准
        amt = 1_000_000_000 * (2 ** i)
        bars.append({"day": f"{d} 10:00:00", "open": "5000", "high": "5050", "low": "4990",
                     "close": "5020", "volume": "10000000", "amount": str(amt)})
    quan_a = analyze_intraday(bars, "sz399317", 240, start_date="2026-11-30", end_date="2026-11-30")
    assert quan_a["vol_basis"] == "amount"
    b = quan_a["bars"][0]
    assert b["amount_ratio_5d"] == pytest.approx(160 / 31, abs=0.01)
    assert b["basis_ratio_5d"] == pytest.approx(160 / 31, abs=0.01)
    assert b["basis_ratio_prev_day"] == pytest.approx(2.0, abs=0.01)
    assert b["volume_ratio_prev_day"] == pytest.approx(1.0, abs=0.01)
    assert [d["amount_yi"] for d in b["prev_days"]] == pytest.approx([160, 80, 40, 20, 10])
    assert [d["volume_wan_lots"] for d in b["prev_days"]] == pytest.approx([10.0] * 5)

    stock = analyze_intraday(bars, "sh603019", 240, start_date="2026-11-30", end_date="2026-11-30")
    assert stock["vol_basis"] == "volume"
    sb = stock["bars"][0]
    assert sb["vol_ratio_5d"] == pytest.approx(1.0, abs=0.01)
    assert sb["basis_ratio_5d"] == pytest.approx(1.0, abs=0.01)
    assert sb["basis_ratio_prev_day"] == pytest.approx(1.0, abs=0.01)


def test_daily_amount_filled_from_120m_bars(monkeypatch):
    import scripts.factor_intraday as fi
    daily = [
        {"day": "2026-12-02", "open": "79.37", "high": "83.10", "low": "79.36", "close": "82.45", "volume": "43056900"},
        {"day": "2026-12-03", "open": "81.65", "high": "82.45", "low": "81.30", "close": "82.20", "volume": "21305000"},
    ]
    intraday = [
        {"day": "2026-12-03 11:30:00", "open": "81.65", "high": "82.45", "low": "81.30",
         "close": "82.20", "volume": "10000000", "amount": "800000000"},
        {"day": "2026-12-03 15:00:00", "open": "82.20", "high": "82.40", "low": "81.50",
         "close": "82.00", "volume": "11305000", "amount": "944367012"},
        {"day": "2026-12-02 15:00:00", "open": "82.00", "high": "83.10", "low": "81.00",
         "close": "82.45", "volume": "43056900", "amount": "3521631159"},
    ]

    def fake(symbol, scale, datalen=None):
        if scale == 240:
            return [dict(x) for x in daily]
        if scale == 120:
            return [dict(x) for x in intraday]
        raise AssertionError(scale)

    monkeypatch.setattr(fi, "fetch_sina_minute_bars", fake)
    rows = fi.fetch_sina_daily_with_amount("sh603019")
    assert float(rows[-1]["amount"]) == pytest.approx(1_744_367_012)
    assert float(rows[-2]["amount"]) == pytest.approx(3_521_631_159)

    res = analyze_intraday(rows, "sh603019", 240)
    b = res["bars"][-1]
    assert b["volume_wan_lots"] == pytest.approx(21.31, abs=0.01)
    assert b["amount_yi"] == pytest.approx(17.44, abs=0.01)
    assert b["vwap"] == pytest.approx(82.0, abs=0.2)
    assert not (res["warning"] or "").count("未返回成交额")
