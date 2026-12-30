from tradingagents.xu import service


def test_market_indices_include_broad_and_star50_indices():
    indices = {item["code"]: item["name"] for item in service.get_config()["market"]["indices"]}
    assert indices["sh000300"] == "沪深300"
    assert indices["sh000016"] == "上证50"
    assert indices["sh000905"] == "中证500"
    assert indices["sh000852"] == "中证1000"
    assert indices["sh000688"] == "科创50"
    assert indices["sh000001"] == "上证指数"
