import json
from concurrent.futures import ThreadPoolExecutor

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
