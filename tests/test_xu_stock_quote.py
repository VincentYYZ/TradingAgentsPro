import pytest

from tradingagents.xu import datasource, service


def test_fetch_quotes_parses_valuation_fields(monkeypatch):
    fields = [""] * 88
    fields[1] = "比亚迪"
    fields[3] = "77.93"
    fields[4] = "74.00"
    fields[6] = "100"
    fields[30] = "20261230161415"
    fields[32] = "5.30"
    fields[33] = "78.00"
    fields[34] = "75.00"
    fields[37] = "1000"
    fields[39] = "22.46"
    fields[44] = "2717.47"
    fields[45] = "7105.03"
    fields[46] = "2.85"
    fields[52] = "23.85"
    raw = 'v_sz002594="' + "~".join(fields) + '";'
    monkeypatch.setattr(datasource, "_get", lambda *args, **kwargs: raw)
    quote = datasource.fetch_quotes(["sz002594"])["sz002594"]
    assert quote["mktcap"] == 7105.03
    assert quote["float_mktcap"] == 2717.47
    assert quote["pe_dynamic"] == 23.85
    assert quote["pe_ttm"] == 22.46
    assert quote["pb"] == 2.85


def test_stock_quote_endpoint_payload(monkeypatch):
    monkeypatch.setattr(service, "fetch_quotes", lambda symbols: {"sz002594": {
        "name": "比亚迪", "price": 77.93, "pct": 5.3, "mktcap": 7105.03,
        "float_mktcap": 2717.47, "pe_dynamic": 23.85, "pe_ttm": 22.46,
        "pb": 2.85, "time": "20261230161415",
    }})
    out = service.stock_quote("002594.SZ")
    assert out["code"] == "002594"
    assert out["mktcap"] == 7105.03
    assert out["pe_dynamic"] == 23.85
    assert out["pb"] == 2.85
    with pytest.raises(ValueError):
        service.stock_quote("bad")
