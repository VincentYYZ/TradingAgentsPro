import pandas as pd
import pytest

from tradingagents.xu import fundamentals


def test_parse_abstract_margins_and_roe():
    df = pd.DataFrame([
        {"选项": "常用指标", "指标": "毛利率", "20260930": 18.519234, "20251231": 17.744529},
        {"选项": "常用指标", "指标": "销售净利率", "20260930": 3.98092, "20251231": 4.199282},
        {"选项": "常用指标", "指标": "净资产收益率(ROE)", "20260930": 8.72, "20251231": 15.31},
        {"选项": "收益质量", "指标": "经营活动净现金/归属母公司的净利润", "20260930": 2.437665, "20251231": 1.812915},
        {"选项": "常用指标", "指标": "营业总收入", "20260930": 566303672000.0, "20251231": 803964958000.0},
        {"选项": "常用指标", "指标": "归母净利润", "20260930": 22344978000.0, "20251231": 32619022000.0},
    ])
    out = fundamentals.parse_abstract(df)
    assert out["report_date"] == "2026-09-30"
    assert out["gross_margin"] == 18.52
    assert out["net_margin"] == 3.98
    assert out["roe"] == 8.72
    assert out["ocf_to_profit"] == 2.44
    assert out["revenue"] == 5663.04
    assert out["net_profit"] == 223.45


def test_parse_balance_and_cash_flow():
    balance = pd.DataFrame([
        {"报告日": "20260930", "应收账款": 56472621000.0, "合同负债": 92946398000.0},
        {"报告日": "20250930", "应收账款": 45000000000.0, "合同负债": 80000000000.0},
    ])
    out = fundamentals.parse_balance_sheet(balance, "20260930")
    assert out["accounts_receivable"] == 564.73
    assert out["accounts_receivable_yoy"] == 25.49
    assert out["contract_liabilities"] == 929.46
    assert out["contract_liabilities_yoy"] == 16.18

    cash = pd.DataFrame([{
        "报告日": "20260930",
        "经营活动产生的现金流量净额": 54469572000.0,
        "购建固定资产、无形资产和其他长期资产所支付的现金": 87379038000.0,
        "筹资活动产生的现金流量净额": -23081574000.0,
        "吸收投资收到的现金": 392000000.0,
        "取得借款收到的现金": 80664854000.0,
        "分配股利、利润或偿付利息所支付的现金": 5575970000.0,
    }])
    out = fundamentals.parse_cash_flow(cash, "20260930")
    assert out["ocf"] == 544.7
    assert out["capex"] == 873.79
    assert out["free_cash_flow"] == -329.09
    assert out["financing_cf"] == -230.82
    assert out["equity_raised"] == 3.92
    assert out["borrowings"] == 806.65
    assert out["dividend_interest_paid"] == 55.76


def test_parse_dividends_and_repurchase():
    divs = pd.DataFrame([
        {"公告日期": "2025-07-22", "派息": 39.74, "进度": "实施"},
        {"公告日期": "2026-07-24", "派息": 3.58, "进度": "实施"},
        {"公告日期": "2026-08-01", "派息": 1.0, "进度": "预案"},
    ])
    out = fundamentals.parse_dividends(divs)
    assert out == {"latest_date": "2026-07-24", "latest_cash_per_10": 3.58, "latest_progress": "实施"}

    rep = fundamentals.parse_repurchase([
        {"progress": "完成实施", "amount": 4e8, "latest_date": "2024-04-30"},
        {"progress": "完成实施", "amount": 1.8e9, "latest_date": "2022-06-15"},
        {"progress": "实施中", "amount": 1e8, "latest_date": "2026-01-01"},
    ])
    assert rep["count"] == 2
    assert rep["completed_amount"] == 22.0
    assert rep["latest_date"] == "2024-04-30"


def test_stock_fundamentals_rejects_bad_code():
    with pytest.raises(ValueError):
        fundamentals.stock_fundamentals("bad")
