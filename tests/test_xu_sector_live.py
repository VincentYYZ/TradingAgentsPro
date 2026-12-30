from tradingagents.xu import em_industry, service


def test_em_sectors_live_averages_constituent_pct(monkeypatch, tmp_path):
    universe = [
        {"code": "600001", "name": "甲", "industry": "行业A", "market": "上交所主板", "mktcap": 100, "pct": 9.0},
        {"code": "600002", "name": "乙", "industry": "行业A", "market": "上交所主板", "mktcap": 90, "pct": 8.0},
        {"code": "000001", "name": "丙", "industry": "行业B", "market": "深交所主板", "mktcap": 80, "pct": -5.0},
        {"code": "000002", "name": "丁", "industry": "行业B", "market": "深交所主板", "mktcap": 70, "pct": 4.0},
    ]
    snap = {"date": "2026-12-29", "updated": "2026-12-29 12:00:00", "universe": universe,
            "all_industry": {u["code"]: {"industry": u["industry"], "market": u["market"]} for u in universe}}
    monkeypatch.setattr(service, "_cache_dir", lambda: tmp_path)
    monkeypatch.setattr(em_industry, "load_snapshot", lambda cache, build_if_missing=False: snap)
    service.memo_clear("em_sectors_live")
    monkeypatch.setattr(service, "fetch_quotes", lambda symbols: {
        "sh600001": {"pct": 2.5}, "sh600002": {"pct": 3.5},
        "sz000001": {"pct": -1.5}, "sz000002": {"pct": 0.5},
    })
    result = service.em_sectors_live(top_n=40)
    assert result["source"] == "腾讯实时行情"
    rows = {row["industry"]: row for row in result["rows"]}
    assert rows["行业A"]["pct"] == 3.0
    assert rows["行业B"]["pct"] == -0.5
    assert rows["行业A"]["count"] == 2
    service.memo_clear("em_sectors_live")


def test_em_sectors_live_falls_back_to_snapshot_pct_when_quotes_fail(monkeypatch, tmp_path):
    universe = [
        {"code": "600001", "name": "甲", "industry": "行业A", "market": "上交所主板", "mktcap": 100, "pct": 1.2},
        {"code": "600002", "name": "乙", "industry": "行业A", "market": "上交所主板", "mktcap": 90, "pct": 2.8},
    ]
    snap = {"date": "2026-12-29", "universe": universe,
            "all_industry": {u["code"]: {"industry": u["industry"], "market": u["market"]} for u in universe}}
    monkeypatch.setattr(service, "_cache_dir", lambda: tmp_path)
    monkeypatch.setattr(em_industry, "load_snapshot", lambda cache, build_if_missing=False: snap)
    service.memo_clear("em_sectors_live")
    monkeypatch.setattr(service, "fetch_quotes", lambda symbols: (_ for _ in ()).throw(RuntimeError("offline")))
    result = service.em_sectors_live(top_n=40)
    assert result["source"] == "行情快照兜底"
    assert result["rows"] == [{"industry": "行业A", "pct": 2.0, "count": 2}]
    service.memo_clear("em_sectors_live")
