from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.xu_routes import router
from tradingagents.xu import service


def test_inspection_holdings_are_independent_from_saved_portfolio(tmp_path, monkeypatch):
    monkeypatch.setenv("XU_CACHE_DIR", str(tmp_path))
    service.save_portfolio(["000001"], merge=False)
    monkeypatch.setattr(service, "_name_maps", lambda cache: ({}, {"002594": "比亚迪", "600519": "贵州茅台"}))
    (tmp_path / "em_industry_universe.json").write_text(
        '{"all_industry": {"002594": {"industry": "乘用车"}, "600519": {"industry": "白酒Ⅱ"}}}',
        encoding="utf-8",
    )
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        assert client.get("/v1/xu/inspection-holdings").json() == {"items": [], "count": 0}
        out = client.post("/v1/xu/inspection-holdings", json={"items": [
            {"code": "002594", "name": "比亚迪"}, {"code": "600519", "name": "贵州茅台"},
        ]}).json()
        assert out["count"] == 2
        assert out["items"] == [
            {"code": "002594", "name": "比亚迪", "industry": "乘用车"},
            {"code": "600519", "name": "贵州茅台", "industry": "白酒Ⅱ"},
        ]
        assert client.post("/v1/xu/inspection-holdings", json={"items": [
            {"code": "002594", "name": "比亚迪"}, {"code": "bad", "name": "错误"},
        ]}).status_code == 400
        out = client.delete("/v1/xu/inspection-holdings/002594").json()
        assert out["count"] == 1 and out["items"][0]["code"] == "600519"
        assert client.delete("/v1/xu/inspection-holdings/bad").status_code == 400
        assert client.delete("/v1/xu/inspection-holdings").json() == {"items": [], "count": 0}

    # The original saved portfolio is untouched by the independent module.
    assert service.saved_portfolio()["tokens"] == ["000001"]
