import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.xu_routes import router
from tradingagents.xu import service


def test_favorites_api_persists_and_deduplicates(tmp_path, monkeypatch):
    monkeypatch.setenv("XU_CACHE_DIR", str(tmp_path))
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        assert client.get("/v1/xu/stock-favorites").json() == {"items": []}
        stocks = [{"code": "002594", "name": "比亚迪"}, {"code": "600519", "name": "贵州茅台"}]
        assert client.post("/v1/xu/stock-favorites", json={"items": stocks}).json()["items"] == stocks
        assert client.post("/v1/xu/stock-favorites", json={"items": stocks}).json()["items"] == stocks
        assert client.post("/v1/xu/stock-favorites", json={"items": [
            {"code": "000001", "name": "平安银行"}, {"code": "bad", "name": "错误"},
        ]}).status_code == 400
        assert client.get("/v1/xu/stock-favorites").json()["items"] == stocks

    # A fresh client and database connection see the persisted list.
    with TestClient(app) as client:
        assert client.get("/v1/xu/stock-favorites").json()["items"] == stocks
        assert client.delete("/v1/xu/stock-favorites/002594").json()["items"] == stocks[1:]
        assert client.delete("/v1/xu/stock-favorites/bad").status_code == 400
    assert service.stock_favorites()["items"] == stocks[1:]


def test_favorites_concurrent_additions(tmp_path, monkeypatch):
    monkeypatch.setenv("XU_CACHE_DIR", str(tmp_path))
    service.stock_favorites()
    stocks = [{"code": f"{i:06d}", "name": f"股票{i}"} for i in range(30)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda stock: service.add_stock_favorites([stock]), stocks))
    assert {item["code"] for item in service.stock_favorites()["items"]} == {item["code"] for item in stocks}


def test_favorites_include_industry_from_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("XU_CACHE_DIR", str(tmp_path))
    (tmp_path / "em_industry_universe.json").write_text(json.dumps({
        "all_industry": {
            "002594": {"industry": "乘用车", "name": "比亚迪"},
            "600570": {"industry": "软件开发", "name": "恒生电子"},
        },
    }, ensure_ascii=False), encoding="utf-8")
    service.add_stock_favorites([
        {"code": "002594", "name": "比亚迪"},
        {"code": "600570", "name": "恒生电子"},
        {"code": "000001", "name": "未分类股票"},
    ])
    assert service.stock_favorites()["items"] == [
        {"code": "002594", "name": "比亚迪", "industry": "乘用车"},
        {"code": "600570", "name": "恒生电子", "industry": "软件开发"},
        {"code": "000001", "name": "未分类股票"},
    ]


def test_favorite_indicators_summary(tmp_path, monkeypatch):
    monkeypatch.setenv("XU_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(service, "_MEMO", {})
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(service, "time", SimpleNamespace(time=lambda: clock.now))
    service.add_stock_favorites([
        {"code": "002594", "name": "比亚迪"},
        {"code": "600519", "name": "贵州茅台"},
    ])

    analyses = []

    def fake_payload(cfg, cache, code, name=None, **kwargs):
        analyses.append(code)
        return {
            "asof": "2026-12-30",
            "bottom_status": "100" if code == "002594" else "idle",
            "position": "4成" if code == "002594" else "空仓",
            "td_text": "底9" if code == "002594" else "—",
        }

    monkeypatch.setattr(service, "_stock_payload", fake_payload)
    quotes = {
        "sz002594": {"price": 78.43, "pct": 0.64, "time": "20261231133100"},
        "sh600519": {"price": 1568.0, "pct": 0, "time": ""},
    }
    monkeypatch.setattr(service, "fetch_quotes", lambda symbols, **kwargs: {
        symbol: quotes[symbol] for symbol in symbols
    })
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        out = client.get("/v1/xu/stock-favorites/indicators?force=true").json()
        quotes["sz002594"].update(pct=0.8, time="20261231133200")
        assert client.get("/v1/xu/stock-favorites/indicators").json()["quotes"]["002594"]["pct"] == 0.64
        clock.now += 11
        live_refresh = client.get("/v1/xu/stock-favorites/indicators").json()
        assert live_refresh["quotes"]["002594"]["pct"] == 0.8
        assert live_refresh["items"] == out["items"]
        assert len(analyses) == 2
        quotes["sz002594"].update(pct=0.9, time="20261231133300")
        refreshed = client.get("/v1/xu/stock-favorites/indicators?force=true").json()
        assert refreshed["quotes"]["002594"]["pct"] == 0.9
        assert refreshed["items"] == out["items"]
        assert len(analyses) == 4
    assert out["count"] == 2
    assert [item["code"] for item in out["favorites"]] == ["002594", "600519"]
    assert out["quotes"] == {"002594": {"price": 78.43, "pct": 0.64, "time": "2026-12-31 13:31:00"}}
    assert out["items"]["002594"] == {
        "asof": "2026-12-30", "bottom_status": "100", "position": "4成", "td_text": "底9",
    }
    assert out["items"]["600519"]["bottom_status"] == "idle"
    assert out["items"]["600519"]["position"] == "空仓"
