from tradingagents.xu import em_industry


def _stock(code, industry, mktcap):
    return {
        "code": code, "name": code, "industry": industry, "mktcap": mktcap,
        "volume": 100.0, "amount_wan": 10.0, "turnover": 1.0, "price": 10.0, "pct": 0.0,
    }


def test_catalog_includes_industry_total_market_cap():
    snapshot = {"universe": [
        _stock("600001", "大行业", 800.0),
        _stock("600002", "大行业", 500.0),
        _stock("000001", "小行业", 100.0),
    ]}
    out = em_industry.catalog(snapshot, top_n=20)
    caps = {row["industry"]: row["mktcap"] for row in out["industries"]}
    assert caps == {"大行业": 1300.0, "小行业": 100.0}
