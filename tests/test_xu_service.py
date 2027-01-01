# -*- coding: utf-8 -*-
"""xu 业务层测试：持仓 token 解析 / 组合分析 / 回测截止日（mock 数据，离线可跑）。"""
import json
import os
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from tradingagents.xu import datasource, service
from tradingagents.xu.scan import simulate_rules
from tradingagents.xu.service import parse_tokens, portfolio_analysis, resolve_token
from tradingagents.xu.xu_rules import analyze


def test_parse_tokens_splits_and_dedupes():
    assert parse_tokens("比亚迪 603019,600519.SH；浪潮信息\n比亚迪") == [
        "比亚迪", "603019", "600519.SH", "浪潮信息",
    ]
    assert parse_tokens(["贵州茅台, 平安银行", "002594"]) == ["贵州茅台", "平安银行", "002594"]
    assert parse_tokens("") == []


def test_resolve_token():
    name_map = {"比亚迪": "002594", "贵州茅台": "600519", "浪潮信息": "000977"}
    assert resolve_token("002594", name_map) == "002594"
    assert resolve_token("600519.SH", name_map) == "600519"
    assert resolve_token("比亚迪", name_map) == "002594"
    assert resolve_token("茅台", name_map) == "600519"  # 包含匹配（唯一）
    assert resolve_token("不存在", name_map) is None
    assert resolve_token("60", name_map) is None  # 模糊命中多个 -> 不解析


def _make_kline():
    closes = np.concatenate([np.full(60, 100.0), np.linspace(100, 80, 30), np.linspace(80, 92, 20)])
    dates = pd.bdate_range("2025-01-01", periods=len(closes))
    return pd.DataFrame({
        "date": dates, "open": closes, "high": closes * 1.01,
        "low": closes * 0.99, "close": closes, "volume": 1e6,
    })


def test_portfolio_analysis_shape():
    fake_list = pd.DataFrame({
        "code": ["002594", "000977"],
        "name": ["比亚迪", "浪潮信息"],
        "mktcap": [1e12, 1e11], "pct": [1.0, -1.0], "price": [85.0, 65.0],
    })
    with patch("tradingagents.xu.service.fetch_stock_list", return_value=fake_list), \
         patch("tradingagents.xu.service.cached_kline", return_value=_make_kline()), \
         patch("tradingagents.xu.service.fetch_quotes", return_value={}), \
         patch("tradingagents.xu.service.load_sw_cache", return_value={"002594": "汽车"}):
        out = portfolio_analysis(["比亚迪", "000977", "不存在的股票"])

    assert out["count"] == 2
    assert out["unresolved"] == ["不存在的股票"]
    codes = {it["code"] for it in out["items"]}
    assert codes == {"002594", "000977"}
    item = out["items"][0]
    for key in ("name", "close", "verdict", "bottom_status", "top_status", "fail_line", "td_bottom",
                "trend_short", "trend_path", "structure_path", "active_path",
                "position", "short_state", "long_state", "industry"):
        assert key in item
    assert item["industry"] == "汽车"
    assert item["position"] in ("满仓", "6成", "4成", "空仓")
    assert item["short_state"] in ("红", "绿")
    assert item["long_state"] in ("粉", "蓝")
    closes = _make_kline()["close"]
    assert item["pct30"] == pytest.approx((closes.iloc[-1] / closes.iloc[-31] - 1) * 100, abs=0.01)
    assert item["pct60"] == pytest.approx((closes.iloc[-1] / closes.iloc[-61] - 1) * 100, abs=0.01)
    assert item["pct120"] is None


def test_indicator_summary_keeps_period_returns():
    from tradingagents.xu.indicator_summary import summarize

    out = summarize({"asof": "2026-12-30", "close": 10, "pct30": -12.5, "pct60": None})
    assert out["pct30"] == -12.5
    assert out["pct60"] is None
    assert out["pct120"] is None


def test_saved_portfolio(tmp_path):
    """服务端持仓清单：保存（替换/合并）/读取；token 归一化为 6 位代码。"""
    from tradingagents.xu import service as xu_service

    fake_list = pd.DataFrame({
        "code": ["002594", "600519", "603019"],
        "name": ["比亚迪", "贵州茅台", "中科曙光"],
    })
    with patch.dict("os.environ", {"XU_CACHE_DIR": str(tmp_path)}), \
         patch("tradingagents.xu.service.fetch_stock_list", return_value=fake_list):
        out = xu_service.save_portfolio(["比亚迪", "603019"], merge=False)
        assert out["tokens"] == ["002594", "603019"]
        out2 = xu_service.save_portfolio(["比亚迪", "600519"], merge=True)
        assert out2["tokens"] == ["002594", "603019", "600519"]
        assert xu_service.saved_portfolio()["tokens"] == out2["tokens"]


def test_sectors_overview_shape():
    """板块概览：31 个行业「板块自身」数据（mock 曲线合成）。"""
    from tradingagents.xu import service as xu_service
    from tradingagents.xu.sectors import SW_L1_LIST

    fake = {ind: {
        "index": None, "members": 5, "breadth": 60.0, "pct5": 1.0, "pct20": 2.0,
        "verdict": "等待：底部钝化成立，等 DIF 转折", "bottom_status": "dunhua",
        "bottom_label": "钝化", "top_status": "none", "position": "空仓",
        "trend_text": "短未过(差2.0%)·长未过(差3.0%)", "td_text": "—",
        "advice": "等待：底部钝化成立，等 DIF 转折", "asof": "2026-10-09", "close": 100.0,
    } for ind in SW_L1_LIST}
    with patch("tradingagents.xu.service.quick_sector_curves", return_value=fake):
        out = xu_service.sectors_overview(force=True)

    assert out["count"] == len(SW_L1_LIST)
    row = out["rows"][0]
    for k in ("industry", "bottom_status", "trend_text", "position", "advice", "td_text"):
        assert k in row


def test_portfolio_asof_forward():
    """持仓支持回测截止日 + 回测观察（fwd_days）。"""
    closes = np.concatenate([np.full(150, 100.0), np.linspace(100, 80, 80), np.linspace(80, 92, 70)])
    dates = pd.bdate_range("2025-01-01", periods=len(closes))
    df = pd.DataFrame({
        "date": dates, "open": closes, "high": closes * 1.01,
        "low": closes * 0.99, "close": closes, "volume": 1e6,
    })
    fake_list = pd.DataFrame({
        "code": ["002594"], "name": ["比亚迪"], "mktcap": [1e12], "pct": [0.0], "price": [85.0],
    })
    i = 219
    cutoff = dates[i].strftime("%Y-%m-%d")
    with patch("tradingagents.xu.service.fetch_stock_list", return_value=fake_list), \
         patch("tradingagents.xu.service.cached_kline", return_value=df) as kline, \
         patch("tradingagents.xu.service.fetch_quotes", return_value={"sz002594": {"pct": 9.9}}):
        out = portfolio_analysis(["比亚迪"], asof=cutoff, fwd_days=5)

    it = out["items"][0]
    assert kline.call_args.kwargs["qfq"]
    assert it["pct"] == round((closes[i] / closes[i - 1] - 1) * 100, 2)
    assert "realtime" not in it
    assert it["asof"] == cutoff
    assert it["fwd_text"] and "｜" in it["fwd_text"]
    assert it["fwd_detail"] and "收益" in it["fwd_detail"]
    assert it["fwd_text"].startswith(("+", "-"))


def test_asof_helpers():
    """回测截止日：K线截断 + 拉取根数估算 + 格式校验。"""
    from tradingagents.xu.datasource import cut_asof, estimate_kline_count
    from tradingagents.xu.service import _norm_asof

    df = _make_kline()
    cut = cut_asof(df, "2025-02-15")
    assert cut["date"].max() <= pd.Timestamp("2025-02-15")
    assert 0 < len(cut) < len(df)
    assert cut_asof(df, None) is df
    assert cut_asof(df, "不是日期") is df
    assert cut_asof(df, "2024-12-31").empty
    assert estimate_kline_count(None, 320) == 320
    assert estimate_kline_count("2026-01-01", 320) >= 320

    assert _norm_asof("2026-09-30") == "2026-09-30"
    assert _norm_asof("") is None
    with pytest.raises(ValueError):
        _norm_asof("20260930")


def test_scan_universe_forward_days():
    """fwd_days：截止日后 N 个交易日的收益 / 区间 / 之后状态 / 纠错标记。"""
    from tradingagents.xu.scan import fwd_display, scan_universe

    closes = np.concatenate([np.full(150, 100.0), np.linspace(100, 70, 90), np.linspace(70, 95, 60)])
    dates = pd.bdate_range("2025-01-01", periods=len(closes))
    df = pd.DataFrame({
        "date": dates, "open": closes, "high": closes * 1.01,
        "low": closes * 0.99, "close": closes, "volume": 1e6,
    })
    i = 219
    cutoff = dates[i].strftime("%Y-%m-%d")
    universe = pd.DataFrame({"code": ["002594"], "name": ["比亚迪"], "mktcap": [1e12]})
    cfg = {"data": {"kline_count": 320, "kline_cache_hours": 6, "fetch_workers": 2},
           "scan": {"min_kline_bars": 120}}
    with patch("tradingagents.xu.scan.batch_klines", return_value={"sz002594": df}):
        res = scan_universe(universe, cfg, Path("."), asof=cutoff, fwd_days=5)

    fwd = res[0]["fwd"]
    assert fwd["days"] == 5 and fwd["bars"] == 5
    assert fwd["pct"] == pytest.approx(round(closes[i + 5] / closes[i] - 1, 4), abs=1e-3)
    assert fwd["asof_end"] == dates[i + 5].strftime("%Y-%m-%d")
    assert fwd["status"] is not None

    cell, title = fwd_display(fwd)
    assert "｜" in cell
    assert "收益" in title and "结构" in title


def test_simulate_rules_dunhua9_reduce():
    """钝化加9和随后确认的顶部结构只减半一次。"""
    from tradingagents.xu.scan import simulate_rules

    closes = np.concatenate([np.linspace(100, 120, 60), np.linspace(120, 110, 12)])
    dates = pd.bdate_range("2025-01-01", periods=len(closes))
    df = pd.DataFrame({
        "date": dates, "open": closes, "high": closes * 1.01,
        "low": closes * 0.99, "close": closes, "volume": 1e6,
    })

    def fake_analyze(sub, name="", code=""):
        i = len(sub) - 1
        top, td_top = {"status": "none"}, 0
        if i >= 66:
            top = {"status": "100", "corrected": False, "correction_line": 130.0}
        elif i >= 60:
            top, td_top = {"status": "dunhua", "correction_line": None}, 9
        return {"top": top, "bottom": {"status": "none"}, "td_top": td_top,
                "channel": {"short": {"state": "红"}, "long": {"state": "粉"}, "position_pct": 1.0},
                "close": float(sub["close"].iloc[-1])}

    with patch("tradingagents.xu.scan.analyze", side_effect=fake_analyze):
        sim = simulate_rules(df, 59, horizon=12)

    actions = [o["action"] for o in sim["ops"]]
    assert actions[0] == "减仓" and sim["ops"][0]["reason"].startswith("顶部钝化")
    assert actions.count("减仓") == 1
    assert sim["ops"][0]["pos_after"] == 0.5
    assert sim["trend_ops"] == []


@pytest.mark.parametrize("side,base,target", [("top", 1.0, 0.5), ("bottom", 0.6, 0.8)])
@pytest.mark.parametrize("count", [8, 9, 10])
def test_dunhua_needs_exact_nine_and_unwinds_on_loss(side, base, target, count):
    df = _make_kline().iloc[:4]

    def signal(sub, *_):
        result = {"bottom": {"status": "none"}, "top": {"status": "none"},
                  "channel": {"position_pct": base, "short": {"state": "红" if base == 1 else "绿"}}}
        result[side]["status"] = "dunhua" if len(sub) < 3 else "invalid"
        result[f"td_{side}"] = count if len(sub) == 1 else 0
        return result

    with patch("tradingagents.xu.scan.analyze", side_effect=signal):
        sim = simulate_rules(df, 0)
    if count == 9:
        assert [op["pos_after"] for op in sim["ops"]] == [target, base]
        assert sim["ops"][1]["signal_date"] == "2025-01-03"
    else:
        assert sim["ops"] == []


def test_corrected_structure_excluded_from_market_and_sector_scans(monkeypatch):
    sample = analyze(_make_kline(), "样本", "002594")
    sample["bottom"].update(status="70", corrected=True)
    monkeypatch.setattr(service, "build_universe", lambda *a, **kw: pd.DataFrame({"code": ["002594"]}))
    monkeypatch.setattr(service, "scan_universe", lambda *a, **kw: [sample])
    monkeypatch.setattr(service, "_memo", lambda key, build, **kw: build())
    market = service.market_scan(["汽车"])
    for scan in (market, service.sector_scan("汽车")):
        assert scan["first_tier"] == []
        assert scan["stats"] == {"corrected": 1}
    assert market["summary"][0]["s70"] == 0


def test_qfq_separate_cache_and_no_raw_substitution(tmp_path, monkeypatch):
    raw = [["2025-01-02", 100, 100, 101, 99, 100]]
    adjusted = [["2025-01-02", 50, 50, 51, 49, 100]]
    node = {"day": raw, "qfqday": adjusted}

    def response(url, **kwargs):
        assert "fqkline/get?param=sz002594,day,,,320,qfq" in url
        return json.dumps({"data": {"sz002594": node}})

    monkeypatch.setattr(datasource, "_get", response)
    _make_kline().to_csv(tmp_path / "sz002594_day.csv", index=False)
    df = datasource.cached_kline("sz002594", "day", 320, tmp_path, qfq=True)
    assert df["close"].iat[0] == 50
    assert datasource.cached_kline("sz002594", "day", 320, tmp_path)["close"].iat[0] == 100
    node["qfqday"] = []
    with pytest.raises(RuntimeError, match="前复权"):
        datasource.fetch_kline("sz002594", qfq=True)
    del node["qfqday"]
    assert datasource.fetch_kline("sz002594", qfq=True)["close"].iat[0] == 100


def test_qfq_cache_without_intraday_bar_refreshes_after_close(tmp_path, monkeypatch):
    fp = tmp_path / "sz002594_qfqday.csv"
    pd.DataFrame({"date": ["2026-12-30"], "close": [77.93]}).to_csv(fp, index=False)
    tz = datasource.CN_TZ
    noon = datetime(2026, 12, 31, 12, tzinfo=tz).timestamp()
    closed = datetime(2026, 12, 31, 15, 6, tzinfo=tz).timestamp()
    os.utime(fp, (noon, noon))
    updated = pd.DataFrame({"date": pd.to_datetime(["2026-12-30", "2026-12-31"]), "close": [77.93, 78.43]})
    with patch.object(datasource, "fetch_kline", return_value=updated) as fetch:
        monkeypatch.setattr(datasource.time, "time", lambda: noon + 60)
        assert datasource.cached_kline("sz002594", "day", 1, tmp_path, qfq=True)["close"].iat[-1] == 77.93
        fetch.assert_not_called()
        monkeypatch.setattr(datasource.time, "time", lambda: closed)
        assert datasource.cached_kline("sz002594", "day", 1, tmp_path, qfq=True)["close"].iat[-1] == 78.43
        fetch.assert_called_once_with("sz002594", "day", 1, qfq=True)


def test_simulate_rules():
    """比较真实指标驱动的模拟与机械持有。"""
    from tradingagents.xu.scan import sim_display, simulate_rules

    closes = np.concatenate([np.linspace(100, 140, 120), np.linspace(140, 132, 6),
                             np.linspace(132, 145, 8), np.linspace(145, 110, 60)])
    dates = pd.bdate_range("2025-01-01", periods=len(closes))
    df = pd.DataFrame({
        "date": dates, "open": closes, "high": closes * 1.01,
        "low": closes * 0.99, "close": closes, "volume": 1e6,
    })
    sim = simulate_rules(df, 130, horizon=55)
    assert sim["bars"] == 55 and sim["start_holding"] is True
    assert any(o["action"] in ("卖出", "减仓") for o in sim["ops"])
    assert sim["sys_pct"] > sim["bh_pct"]

    cell, title = sim_display(sim)
    assert "｜" in cell and "系统" in title and "机械持有" in title


def test_simulate_next_open_cost_and_blocked_sell():
    from tradingagents.xu.scan import simulate_rules

    df = pd.DataFrame({
        "date": pd.bdate_range("2025-01-01", periods=5),
        "open": [100, 100, 90, 0, 80], "close": [100, 100, 90, 0, 85],
        "high": [101, 101, 90, 0, 90], "low": [99, 99, 90, 0, 79],
        "volume": [100, 100, 100, 0, 100],
    })

    def fake_analyze(sub, *_):
        weight = 0.4 if len(sub) == 1 else 0.0
        return {"top": {"status": "none"}, "bottom": {"status": "none"},
                "channel": {"short": {"state": "红" if weight else "绿"}, "position_pct": weight}}

    with patch("tradingagents.xu.scan.analyze", side_effect=fake_analyze):
        sim = simulate_rules(df, 0)
        assert simulate_rules(df, 4) is None
    assert sim["start_pos"] == 0.4
    assert sim["ops"] == sim["trend_ops"]
    assert len(sim["ops"]) == 1
    op = sim["ops"][0]
    assert (op["signal_date"], op["date"], op["price"]) == ("2025-01-02", "2025-01-07", 80)
    assert sim["sys_pct"] == pytest.approx(0.6 + 0.4 * 0.8 * (1 - 0.0008) - 1)
    assert sim["bh_pct"] == pytest.approx(-0.15)


def test_simulate_structure_correction_keeps_trend_base():
    from tradingagents.xu.scan import simulate_rules

    df = pd.DataFrame({
        "date": pd.bdate_range("2025-01-01", periods=4),
        "open": 100, "close": 100, "high": 101, "low": 99, "volume": 100,
    })

    def fake_analyze(sub, *_):
        i = len(sub) - 1
        bottom = {"status": "none"} if i == 0 else {"status": "100", "corrected": i >= 2}
        return {"top": {"status": "none"}, "bottom": bottom,
                "channel": {"short": {"state": "绿"}, "position_pct": 0.6}}

    with patch("tradingagents.xu.scan.analyze", side_effect=fake_analyze):
        sim = simulate_rules(df, 0)
    assert sim["trend_ops"] == []
    assert sim["trend_pct"] == pytest.approx(0)
    assert [op["pos_after"] for op in sim["ops"]] == pytest.approx([0.8, 0.6])
    assert sim["ops"][1]["reason"].startswith("结构纠错")
    assert sim["pos"] == pytest.approx(0.6)
    assert sim["sys_pct"] < 0


def test_cached_kline_min_rows(tmp_path):
    """回测需要更长历史时：缓存根数不足则重新拉取。"""
    from tradingagents.xu import datasource

    df = _make_kline()
    (tmp_path / "sz002594_day.csv").write_text(df.to_csv(index=False), encoding="utf-8")
    with patch("tradingagents.xu.datasource.fetch_kline", return_value=df) as fetch:
        out = datasource.cached_kline("sz002594", "day", 320, tmp_path)
        assert fetch.call_count == 0 and len(out) == len(df)
        datasource.cached_kline("sz002594", "day", 600, tmp_path, min_rows=500)
        assert fetch.call_count == 1


def test_scan_universe_asof_truncates():
    """scan_universe(asof=...) 按截止日截断后再分析，asof 反映截断日。"""
    from tradingagents.xu.scan import scan_universe

    closes = np.concatenate([np.full(150, 100.0), np.linspace(100, 80, 80), np.linspace(80, 95, 70)])
    dates = pd.bdate_range("2025-01-01", periods=len(closes))
    df = pd.DataFrame({
        "date": dates, "open": closes, "high": closes * 1.01,
        "low": closes * 0.99, "close": closes, "volume": 1e6,
    })
    cutoff = dates[219].strftime("%Y-%m-%d")
    universe = pd.DataFrame({"code": ["002594"], "name": ["比亚迪"], "mktcap": [1e12]})
    cfg = {
        "data": {"kline_count": 320, "kline_cache_hours": 6, "fetch_workers": 2},
        "scan": {"min_kline_bars": 120},
    }
    with patch("tradingagents.xu.scan.batch_klines", return_value={"sz002594": df}):
        res = scan_universe(universe, cfg, Path("."), asof=cutoff)
        latest = scan_universe(universe, cfg, Path("."))

    assert len(res) == 1 and len(latest) == 1
    assert res[0]["asof"] == cutoff
    assert latest[0]["asof"] == dates[-1].strftime("%Y-%m-%d")
