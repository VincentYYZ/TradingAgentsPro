import pytest

from tradingagents.xu import em_industry, service


@pytest.mark.parametrize(("code", "market", "expected"), [
    ("600000", "上交所主板", True),
    ("605001", "上交所主板", True),
    ("000001", "深交所主板", True),
    ("003001", "深交所主板", True),
    ("600079", "上交所风险警示板", True),
    ("300001", "深交所创业板", False),
    ("300001", "深交所主板", False),
    ("688001", "上交所科创板", False),
    ("688001", "上交所主板", False),
    ("920001", "北京证券交易所", False),
    ("600000", None, False),
    ("6000000", "上交所主板", False),
])
def test_main_board_identification(code, market, expected):
    assert em_industry.is_main_board_stock(code, market) is expected


def test_holdings_rankings_filter_before_selecting_top20(monkeypatch):
    codes = [f"60{i:04d}" for i in range(25)]
    universe = [{
        "code": code, "name": code, "mktcap": 100 + i, "volume": 200 - i,
        "amount_wan": 1, "turnover": 1, "price": 1, "pct": 0,
    } for i, code in enumerate(codes)]
    all_industry = {code: {"industry": "测试", "market": "上交所主板"} for code in codes}
    all_industry.update({
        "300001": {"industry": "测试", "market": "深交所创业板"},
        "688001": {"industry": "测试", "market": "上交所科创板"},
        "920001": {"industry": "测试", "market": "北京证券交易所"},
        "300002": {"industry": "测试", "market": "深交所主板"},
        "600099": {"industry": "测试", "market": "上交所风险警示板", "name": "ST测试"},
        "600100": {"industry": "其他", "market": "上交所主板"},
    })
    tokens = codes + ["300001", "688001", "920001", "300002", "600099", "600100"]
    snap = {"universe": universe, "all_industry": all_industry}
    monkeypatch.setattr(service, "saved_portfolio", lambda: {"tokens": tokens})
    monkeypatch.setattr(service.limit_up_stats, "get_day", lambda: None)
    monkeypatch.setattr(em_industry, "load_snapshot", lambda cache: snap)
    monkeypatch.setattr(em_industry, "industry_stocks", lambda *args, **kwargs: {"stocks": []})
    requested = []

    def fetch_missing(codes):
        requested.extend(codes)
        return {"600099": {"mktcap": 150, "volume": 300}}

    monkeypatch.setattr(em_industry, "fetch_quotes_full", fetch_missing)
    monkeypatch.setattr(service, "_stock_payload", lambda *args, **kwargs: None)
    result = service.em_industry_stocks("测试", top_n=20)
    assert tokens == codes + ["300001", "688001", "920001", "300002", "600099", "600100"]
    assert requested == ["600099"]
    assert result["holdings_count"] == 26
    assert len(result["leaders"]["cap_list"]) == len(result["leaders"]["volume_list"]) == 20
    assert result["leaders"]["cap"]["code"] == result["leaders"]["volume"]["code"] == "600099"
    assert [item["rank_cap"] for item in result["leaders"]["cap_list"]] == list(range(1, 21))
    assert [item["rank_vol"] for item in result["leaders"]["volume_list"]] == list(range(1, 21))
    assert all(item["code"].startswith("60") for item in result["holdings"])


def test_volume_pool_filters_to_main_board_holdings(monkeypatch):
    monkeypatch.setattr(service, "saved_portfolio", lambda: {"tokens": ["000001", "300001", "688001"]})
    monkeypatch.setattr(service.volume_pool, "pool_industry_stocks", lambda *args: {
        "stocks": [
            {"code": "000001", "market": "深交所主板"},
            {"code": "300001", "market": "深交所创业板"},
            {"code": "688001", "market": "上交所科创板"},
            {"code": "600000", "market": "上交所主板"},
        ],
    })
    result = service.volume_pool_industry("测试")
    assert result["count"] == 1
    assert [item["code"] for item in result["stocks"]] == ["000001"]


def test_industry_top20_fills_from_all_main_board_and_marks_holdings(monkeypatch):
    universe = [{
        "code": f"00{i:04d}", "name": f"股票{i}", "industry": "测试", "market": "深交所主板",
        "mktcap": 100 + i, "volume": 100 + i, "amount_wan": 1, "turnover": 1,
        "price": 1, "pct": 0,
    } for i in range(30)]
    all_industry = {u["code"]: {"industry": "测试", "market": "深交所主板"} for u in universe}
    held = [u["code"] for u in universe[-10:]]
    snap = {"universe": universe, "all_industry": all_industry}
    monkeypatch.setattr(service, "saved_portfolio", lambda: {"tokens": held})
    monkeypatch.setattr(service.limit_up_stats, "get_day", lambda: None)
    monkeypatch.setattr(em_industry, "load_snapshot", lambda cache: snap)
    monkeypatch.setattr(em_industry, "industry_stocks", lambda *args, **kwargs: {"stocks": []})
    monkeypatch.setattr(service, "_stock_payload", lambda *args, **kwargs: None)
    result = service.em_industry_stocks("测试", top_n=20)
    assert result["main_board_count"] == 30
    assert result["holdings_count"] == 10
    assert len(result["leaders"]["cap_list"]) == len(result["leaders"]["volume_list"]) == 20
    assert sum(1 for h in result["leaders"]["cap_list"] if h["held"]) == 10
    assert sum(1 for h in result["leaders"]["volume_list"] if h["held"]) == 10
    assert all(h["market"] == "深交所主板" for h in result["leaders"]["cap_list"])


def test_industry_top20_reports_when_industry_has_fewer_than_twenty_main_board(monkeypatch):
    universe = [{
        "code": f"60{i:04d}", "name": f"股票{i}", "industry": "测试", "market": "上交所主板",
        "mktcap": 100 + i, "volume": 200 - i, "amount_wan": 1, "turnover": 1,
        "price": 1, "pct": 0,
    } for i in range(10)]
    all_industry = {u["code"]: {"industry": "测试", "market": "上交所主板"} for u in universe}
    snap = {"universe": universe, "all_industry": all_industry}
    monkeypatch.setattr(service, "saved_portfolio", lambda: {"tokens": [u["code"] for u in universe]})
    monkeypatch.setattr(service.limit_up_stats, "get_day", lambda: None)
    monkeypatch.setattr(em_industry, "load_snapshot", lambda cache: snap)
    monkeypatch.setattr(em_industry, "industry_stocks", lambda *args, **kwargs: {"stocks": []})
    monkeypatch.setattr(service, "_stock_payload", lambda *args, **kwargs: None)
    result = service.em_industry_stocks("测试", top_n=20)
    assert result["main_board_count"] == 10
    assert len(result["leaders"]["cap_list"]) == len(result["leaders"]["volume_list"]) == 10
