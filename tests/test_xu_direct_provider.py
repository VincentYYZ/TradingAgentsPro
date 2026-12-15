# -*- coding: utf-8 -*-
"""xu_direct provider 单元测试（离线：mock 网络层）。"""
import json
from unittest.mock import patch

import pandas as pd
import pytest

from tradingagents.dataflows.providers.xu_direct_provider import XuDirectProvider, _tencent_symbol


def test_symbol_normalization():
    assert _tencent_symbol("600519.SH") == "sh600519"
    assert _tencent_symbol("000001.SZ") == "sz000001"
    assert _tencent_symbol("600519") == "sh600519"
    assert _tencent_symbol("300750") == "sz300750"
    with pytest.raises(NotImplementedError):
        _tencent_symbol("AAPL")


def test_get_realtime_quotes_schema():
    provider = XuDirectProvider()
    fake_line = (
        'v_sh600519="1~贵州茅台~600519~1800.00~1795.00~1790.00~50000~0~0~0.00~0~0.00~0~0.00~0~0.00~0~0.00~0~0.00~0~0.00~0~0.00~0~0.00~0~0.00~0~~20261010150000~'
        '5.00~0.28~1810.00~1785.00~1800.00/50000/90000000~50000~9000~0.40~20.00~~1810.00~1785.00~1.39~22000.00~23000.00~0.00~-1~-1~2.00~0~1795.00~'
        + "~" * 10
        + '90000000.0000~0.0000~0~ ~ZS~0.00~0.00~0.00~0.00~0.00~0.00~0.00~0.00~0.00~0.00~0.00~0.00~0.00~0.00~0.00~0.00~0.00~0.00~0.00~0.00~0.00~0.00~0.00~0.00~0.00~CNY~0~~0.00~0";'
    )
    with patch("tradingagents.xu.datasource._get", return_value=fake_line):
        result = provider.get_realtime_quotes(["600519.SH", "AAPL"])
    data = json.loads(result)
    assert "600519.SH" in data
    q = data["600519.SH"]
    assert q["price"] == 1800.0
    assert q["previous_close"] == 1795.0
    assert q["change"] == 5.0
    assert q["source"] == "tencent"


def test_get_stock_data_format():
    provider = XuDirectProvider()
    df = pd.DataFrame({
        "date": pd.to_datetime(["2026-09-30", "2026-10-08", "2026-10-09"]),
        "open": [10.0, 10.2, 10.4], "high": [10.5, 10.6, 10.8],
        "low": [9.9, 10.1, 10.3], "close": [10.2, 10.4, 10.7],
        "volume": [1000.0, 1200.0, 1500.0],
    })
    with patch("tradingagents.xu.datasource.fetch_kline", return_value=df):
        text = provider.get_stock_data("600519.SH", "2026-09-28", "2026-10-09")
    assert text.startswith("# Stock data for 600519.SH")
    assert "Date,Open,High,Low,Close,Volume,Dividends,Stock Splits" in text
    assert "2026-10-09" in text


def test_unimplemented_methods_raise():
    provider = XuDirectProvider()
    with pytest.raises(NotImplementedError):
        provider.get_fundamentals("600519.SH")
    with pytest.raises(NotImplementedError):
        provider.get_news("600519.SH", "2026-01-01", "2026-01-31")
