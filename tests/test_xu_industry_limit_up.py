from tradingagents.xu import em_industry, service


def _setup_holdings(monkeypatch):
    codes = [f"60{i:04d}" for i in range(26)]
    all_industry = {code: {"industry": "测试", "market": "上交所主板"} for code in codes}
    all_industry.update({
        "600090": {"industry": "测试", "market": "上交所主板"},
        "600091": {"industry": "其他", "market": "上交所主板"},
        "300001": {"industry": "测试", "market": "深交所创业板"},
        "688001": {"industry": "测试", "market": "上交所科创板"},
    })
    universe = [{
        "code": code, "name": f"股票{i}", "mktcap": 100 + i, "volume": 100 + i,
        "amount_wan": 1, "turnover": 1, "price": 10, "pct": 0,
    } for i, code in enumerate(codes)]
    snap = {"universe": universe, "all_industry": all_industry}
    monkeypatch.setattr(service, "saved_portfolio", lambda: {
        "tokens": codes + ["600091", "300001", "688001"],
    })
    monkeypatch.setattr(em_industry, "load_snapshot", lambda cache: snap)
    monkeypatch.setattr(em_industry, "industry_stocks", lambda *args, **kwargs: {"stocks": []})
    return codes


def test_limit_up_matches_industry_main_board_holdings_even_outside_top20(monkeypatch):
    codes = _setup_holdings(monkeypatch)
    monkeypatch.setattr(service.limit_up_stats, "get_day", lambda: {
        "date": "2026-12-25", "updated": "2026-12-25 16:30:00",
        "zt_pool": [
            {"code": codes[0], "industry": "不同的行业名称", "price": 12.5, "pct": 10,
             "limit_days": 2, "first_seal": "10:00:00", "seal_fund": 30000},
            {"code": codes[0], "price": 99},
            {"code": "600090", "industry": "测试"},
            {"code": "600091", "industry": "测试"},
            {"code": "300001", "industry": "测试"},
            {"code": "688001", "industry": "测试"},
        ],
    })
    indicator_codes = []

    def fake_stock(cfg, cache, code, **kwargs):
        indicator_codes.append(code)
        return {"close": 12.5, "asof": "2026-12-25"}

    monkeypatch.setattr(service, "_stock_payload", fake_stock)
    result = service.em_industry_stocks("测试")
    limit = result["limit_up"]
    assert limit["date"] == "2026-12-25"
    assert [item["code"] for item in limit["items"]] == [codes[0]]
    assert limit["items"][0]["limit_up"]["price"] == 12.5
    assert limit["items"][0]["indicator"]["asof"] == "2026-12-25"
    assert codes[0] in indicator_codes
    assert codes[0] not in {item["code"] for item in result["leaders"]["cap_list"]}
    assert codes[0] not in {item["code"] for item in result["leaders"]["volume_list"]}
    assert len(result["leaders"]["cap_list"]) == len(result["leaders"]["volume_list"]) == 20


def test_unavailable_limit_cache_does_not_break_holdings(monkeypatch):
    _setup_holdings(monkeypatch)
    monkeypatch.setattr(service.limit_up_stats, "get_day", lambda: None)
    monkeypatch.setattr(service, "_stock_payload", lambda *args, **kwargs: None)
    result = service.em_industry_stocks("测试")
    assert result["limit_up"]["items"] == []
    assert "暂无" in result["limit_up"]["error"]
    assert result["holdings_count"] == 26
    assert len(result["leaders"]["cap_list"]) == 20
