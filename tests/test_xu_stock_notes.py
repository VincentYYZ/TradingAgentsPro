from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.xu_routes import router


def test_stock_notes_persist_update_and_delete(tmp_path, monkeypatch):
    monkeypatch.setenv("XU_CACHE_DIR", str(tmp_path))
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        assert client.get("/v1/xu/stock-notes").json() == {"notes": {}}
        saved = client.put("/v1/xu/stock-notes/002594", json={"text": "关注日线底部结构"}).json()
        assert saved["code"] == "002594"
        assert saved["text"] == "关注日线底部结构"
        assert client.get("/v1/xu/stock-notes").json()["notes"] == {"002594": "关注日线底部结构"}
        client.put("/v1/xu/stock-notes/002594", json={"text": "等待 DIF 转折"})
        assert client.get("/v1/xu/stock-notes").json()["notes"] == {"002594": "等待 DIF 转折"}
        assert client.put("/v1/xu/stock-notes/bad", json={"text": "x"}).status_code == 400
        assert client.put("/v1/xu/stock-notes/002594", json={"text": "x" * 5001}).status_code == 422

    with TestClient(app) as client:
        assert client.get("/v1/xu/stock-notes").json()["notes"] == {"002594": "等待 DIF 转折"}
        client.put("/v1/xu/stock-notes/002594", json={"text": "  "})
        assert client.get("/v1/xu/stock-notes").json() == {"notes": {}}
