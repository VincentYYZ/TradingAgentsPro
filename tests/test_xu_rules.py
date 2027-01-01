# -*- coding: utf-8 -*-
"""徐老师结构引擎（tradingagents.xu）单元测试：钝化 → DIF转折70% → 金叉100% → 未触发地板。

全部使用合成数据，不依赖网络。
"""
from unittest.mock import patch

import numpy as np
import pandas as pd

from tradingagents.xu.indicators import dif_ge, duokong_channel, sig2, trunc_sig2
from tradingagents.xu.scan import simulate_rules
from tradingagents.xu.xu_rules import analyze


def _df(closes):
    closes = np.asarray(closes, dtype=float)
    dates = pd.bdate_range("2025-01-01", periods=len(closes))
    return pd.DataFrame({
        "date": dates,
        "open": closes,
        "high": closes * 1.01,
        "low": closes * 0.99,
        "close": closes,
        "volume": 1e6,
    })


def test_sig2_and_dif_ge():
    """两位有效数字口径：同数量级小幅差异视为持平；跨数量级按数值比较。"""
    assert sig2(-1.5804) == -15
    assert sig2(-2.757) == -27
    assert sig2(0.806) == 80
    assert dif_ge(-1.5771, -1.5804)
    assert not dif_ge(-1.75, -1.58)
    assert dif_ge(-2.07, -2.76)


def test_bottom_structure_full_cycle():
    """急跌 → 反弹 → 缓跌创新低（钝化）→ 回升（70%）→ 金叉（100%）。"""
    warmup = np.full(60, 100.0)
    decline1 = np.linspace(100, 80, 30)   # 第一波下跌（急）
    rally = np.linspace(80, 93, 16)       # 反弹
    decline2 = np.linspace(93, 77, 26)    # 第二波下跌（更低点、更缓）
    rebound = np.linspace(77, 90, 22)     # 回升（DIF 转折 + 金叉）
    closes = np.concatenate([warmup, decline1, rally, decline2, rebound])
    res = analyze(_df(closes), "合成样本")
    b = res["bottom"]
    assert b["status"] in ("70", "100"), b["label"]
    assert b["ref"] is not None
    assert b["turned"] is True
    if b["status"] == "100":
        assert b["golden"] is True
        assert b["golden_date"] is not None


def test_untriggered_floor():
    """价格未跌破前低 -> 未触发（idle），并给出地板参照。"""
    warmup = np.full(60, 100.0)
    decline1 = np.linspace(100, 82, 28)
    rally = np.linspace(82, 90, 14)
    shallow_dip = np.linspace(90, 85, 12)  # 85 > 82，未创新低
    closes = np.concatenate([warmup, decline1, rally, shallow_dip])
    res = analyze(_df(closes), "地板样本")
    b = res["bottom"]
    assert b["status"] == "idle", b["label"]
    assert b["floor"] is not None
    assert b["floor"]["ext"] <= 82 * 1.01


def test_wick_alone_does_not_trigger_structure():
    closes = np.r_[np.full(60, 100.), np.linspace(100, 82, 28),
                   np.linspace(82, 90, 14), np.linspace(90, 85, 12)]
    for prices, side, column, wick in [(closes, "bottom", "low", 78), (200 - closes, "top", "high", 122)]:
        df = _df(prices)
        df.loc[len(df) - 1, column] = wick
        assert analyze(df)[side]["status"] == "idle"


def test_simulation_trades_dif_turn_once_before_cross():
    closes = np.r_[np.full(60, 100.), np.linspace(100, 80, 30), np.linspace(80, 93, 16),
                   np.linspace(93, 77, 26), np.linspace(77, 90, 22)]
    for prices, side, target in [(closes, "bottom", 0.2), (200 - closes, "top", 0.5)]:
        df = _df(prices)
        turn = analyze(df.iloc[:135])[side]
        assert turn["status"] == "70" and turn["correction_line"] is None
        assert analyze(df.iloc[:137])[side]["status"] == "100"
        sim = simulate_rules(df, 120, horizon=20)
        assert len(sim["ops"]) == 1
        op = sim["ops"][0]
        assert op["signal_date"] == turn["turn_date"] == "2025-07-08"
        assert op["date"] == "2025-07-09" and op["pos_after"] == target


def test_no_structure_when_flat():
    """单边横盘（角线段不足）-> 无结构。"""
    closes = np.full(80, 50.0)
    res = analyze(_df(closes), "横盘样本")
    assert res["bottom"]["status"] in ("none", "idle")


def test_analyze_returns_expected_fields():
    closes = np.concatenate([np.full(60, 100.0), np.linspace(100, 80, 30), np.linspace(80, 92, 20)])
    res = analyze(_df(closes), "字段样本", code="000001")
    for key in ("asof", "close", "dif", "dea", "bar", "bottom", "top", "ma", "verdict", "td_bottom", "channel"):
        assert key in res
    assert res["code"] == "000001"
    assert res["ma"]["ma5"] is not None
    assert res["channel"]["position"] in ("满仓", "6成", "4成", "空仓")
    assert res["channel"]["short"]["since_date"] is not None


def test_is_corrected():
    """结构形成后：底部收盘创新低 / 顶部收盘创新高 -> 已纠错（信号失效）。"""
    from tradingagents.xu.xu_rules import _is_corrected

    closes = np.array([10.0, 11.0, 12.0, 9.5, 10.5])
    assert _is_corrected("bottom", {"status": "100", "correction_line": 10.0, "end_idx": 1}, closes) is True
    assert _is_corrected("top", {"status": "100", "correction_line": 11.5, "end_idx": 1}, closes) is True
    assert _is_corrected("bottom", {"status": "100", "correction_line": 9.0, "end_idx": 1}, closes) is False
    assert _is_corrected("top", {"status": "70", "correction_line": 15.0, "end_idx": 1}, closes) is False
    assert _is_corrected("bottom", {"status": "dunhua", "correction_line": 10.0, "end_idx": 1}, closes) is None


def test_advice_decision_tree():
    """建议（决策树）：顶部信号 → 底部信号 → 无结构时看趋势。"""
    from tradingagents.xu.xu_rules import _advice

    ch_red = {"short": {"state": "红"}, "long": {"state": "粉"}, "position": "满仓"}
    ch_green = {"short": {"state": "绿"}, "long": {"state": "蓝"}, "position": "空仓"}
    top100 = {"status": "100", "corrected": False, "correction_line": 100.0}
    top_corr = {"status": "100", "corrected": True, "correction_line": 100.0}
    b100 = {"status": "100", "corrected": False, "correction_line": 90.0}
    none_b = {"status": "none"}

    assert "存续" in _advice(none_b, top100, ch_red)
    assert "收盘突破 100.00" in _advice(none_b, dict(top100, event="确认"), ch_green)
    assert "已纠错" in _advice(none_b, top_corr, ch_red)
    assert "顶底结构并存" in _advice(b100, top100, ch_red)
    assert "收盘跌破 90.00" in _advice(dict(b100, event="形成"), top_corr, ch_green)
    assert "无新结构" in _advice(none_b, none_b, ch_red)
    assert "6成" in _advice(none_b, none_b, dict(ch_green, position="6成"))


def test_td_display():
    """九转列文案：<6 不显示；6~8 预警；9=成立；>9 显示 9·续N。"""
    from tradingagents.xu.indicators import td_display

    assert td_display(0, 1) == "—"
    assert td_display(4, 0) == "—"
    assert td_display(7, 0) == "底7"
    assert td_display(9, 0) == "底9"
    assert td_display(13, 0) == "底9·续4"
    assert td_display(0, 18) == "顶9·续9"
    assert td_display(9, 7) == "底9 顶7"


def test_channel_trend_text():
    """趋势列文案：未过=距突破还差%；已过=距破位还有%。"""
    from tradingagents.xu.indicators import channel_trend_text

    ch = {
        "close": 100.0,
        "short": {"upper": 102.0, "lower": 96.0, "state": "绿", "flip_gap": 2.0, "flip_to": "红"},
        "long": {"upper": 110.0, "lower": 90.0, "state": "粉", "flip_gap": 10.0, "flip_to": "蓝"},
    }
    assert channel_trend_text(ch) == "短未过(差2.0%)·长已过(距破10.0%)"


def test_verdict_trend_context():
    """存量结构不因趋势不同而重复提示买入。"""
    closes = np.concatenate([np.full(60, 100.0), np.linspace(100, 80, 30), np.linspace(80, 93, 16),
                             np.linspace(93, 77, 26), np.linspace(77, 90, 22)])
    res = analyze(_df(closes), "趋势支持样本")
    assert res["bottom"]["status"] == "100"
    assert res["channel"]["short"]["state"] == "红"
    assert "存续" in res["verdict"] and "买入信号" not in res["verdict"]

    fake = {
        "close": 90.0,
        "short": {"upper": 95.0, "lower": 88.0, "state": "绿", "since": 0, "flip_gap": 5.0, "flip_to": "红"},
        "long": {"upper": 100.0, "lower": 92.0, "state": "蓝", "since": 0, "flip_gap": 10.0, "flip_to": "粉"},
        "short_span": 25, "long_span": 90, "position": "空仓", "position_pct": 0, "note": "test",
    }
    with patch("tradingagents.xu.xu_rules.duokong_channel", return_value=fake):
        res2 = analyze(_df(closes), "逆势样本")
    assert res2["bottom"]["status"] == "100"
    assert "存续" in res2["verdict"] and "逆势试错" not in res2["verdict"]
    assert res2["bottom"]["correction_line"] == res["bottom"]["correction_line"]


def test_duokong_channel_states_and_position():
    """仿多空通道：滞回状态机（站上上轨翻多/跌破下轨翻空）+ 四象限仓位。"""
    def ch(closes):
        closes = np.asarray(closes, dtype=float)
        return duokong_channel(closes * 1.01, closes * 0.99, closes)

    up = ch(np.linspace(100, 160, 220))
    assert (up["long"]["state"], up["short"]["state"]) == ("粉", "红")
    assert up["position"] == "满仓"

    pullback = ch(np.concatenate([np.linspace(100, 160, 220), np.linspace(160, 152, 20)]))
    assert (pullback["long"]["state"], pullback["short"]["state"]) == ("粉", "绿")
    assert pullback["position"] == "6成"
    assert pullback["short"]["flip_to"] == "红" and pullback["short"]["flip_gap"] > 0

    deep = ch(np.concatenate([np.linspace(100, 160, 220), np.linspace(160, 100, 160)]))
    assert (deep["long"]["state"], deep["short"]["state"]) == ("蓝", "绿")
    assert deep["position"] == "空仓"
    assert deep["long"]["flip_to"] == "粉" and deep["long"]["flip_gap"] > 0


def test_trunc_sig2_cross_decade():
    """trunc_sig2 按原数量级截断两位有效数字，跨越 10^k 边界保持单调。"""
    assert trunc_sig2(-10.23) == -10.0
    assert trunc_sig2(-9.94) == -9.9
    assert trunc_sig2(-9.94) > trunc_sig2(-10.23)
    assert trunc_sig2(-1.5804) == trunc_sig2(-1.5771)
    assert trunc_sig2(0.0806) == trunc_sig2(0.0809)


def test_invalid_dunhua_does_not_resurrect_as_100():
    """钝化期间跌破失效线后，哪怕后续反弹并金叉翻红，也不得复活成结构 100%。"""
    closes = np.concatenate([
        np.full(60, 100.0),
        np.linspace(100, 93, 16),   # 第一波下跌，建立参照段（fail_line ≈ -1.64）
        np.linspace(93, 96, 12),    # 反弹翻红
        np.array([94, 91, 88.0, 90.0, 89.5, 89.2, 89.0, 88.8, 88.6, 88.5, 88.4, 88.3, 88.2, 88.1]),
        np.linspace(88.1, 95, 16),  # 反弹金叉翻红（bar > 0），但段内最低 DIF 已破 -1.64
    ])
    res = analyze(_df(closes), "失效不复活样本")
    b = res["bottom"]
    assert res["bar"] > 0
    assert b["status"] == "invalid"
    assert "钝化消失" in b["label"]


def test_70_percent_dif_reversal_correction():
    """70% 阶段（未金叉前）DIF 反向转折 -> 触发 70% 已纠错。"""
    from tradingagents.xu.xu_rules import _advice, _is_corrected, _verdict

    ch_red = {"short": {"state": "红"}, "long": {"state": "粉"}, "position": "满仓"}
    s70_corr = {"status": "70", "rev_corrected": True, "corrected": True, "correction_line": 90.0}
    assert _is_corrected("bottom", s70_corr, np.array([95.0])) is True
    assert "70%已纠错" in _advice(s70_corr, {"status": "none"}, ch_red)
    assert "70% 已纠错" in _verdict(s70_corr, {"status": "none"}, ch_red)
    assert "70%已纠错" in _advice({"status": "none"}, s70_corr, ch_red)
    assert "70% 已纠错" in _verdict({"status": "none"}, s70_corr, ch_red)

    closes = np.concatenate([
        np.full(60, 100.0),
        np.linspace(100, 76, 18),
        np.linspace(76, 95, 22),
        np.linspace(95, 75, 28),
        np.array([76.2, 77.2, 77.5, 75.0, 72.5]),
    ])
    res = analyze(_df(closes), "70%纠错样本")
    b = res["bottom"]
    assert b["status"] == "70"
    assert b["corrected"] is True
    assert "70% 已纠错" in res["verdict"]
    assert res["structure_path"] == "结构⚠已纠错"
