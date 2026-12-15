from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import factor_model_service as service


@pytest.fixture
def client():
    return TestClient(service.app)


def test_home_has_optimization_entry(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "/optimization" in response.text
    assert "仅本地缓存" in response.text


def test_optimization_uses_latest_completed_report(client, tmp_path, monkeypatch):
    monkeypatch.setattr(service, "SEARCH_REPORTS", tmp_path)
    assert client.get("/optimization").status_code == 404
    directory = tmp_path / "run"
    directory.mkdir()
    (directory / "report.html").write_text("ok")
    response = client.get("/optimization", follow_redirects=False)
    assert response.headers["location"] == "/factor-search/run/report.html"


def test_post_is_offline_and_redirects(client, tmp_path, monkeypatch):
    monkeypatch.setattr(service, "SEARCH_REPORTS", tmp_path)
    observed = {}

    def fake_run(output, start, end, holdout, offline):
        observed.update(start=start, end=end, holdout=holdout, offline=offline)

    monkeypatch.setattr(service, "run_experiment", fake_run)
    response = client.post("/optimize", data={"holdout": 42}, follow_redirects=False)
    assert response.status_code == 303
    assert observed["offline"] is True
    assert observed["holdout"] == 42
    assert not service.SEARCH_LOCK.locked()


def test_bounds_and_concurrency(client):
    assert client.post("/optimize", data={"holdout": 1}).status_code == 422
    service.SEARCH_LOCK.acquire()
    try:
        assert client.post("/optimize").status_code == 409
    finally:
        service.SEARCH_LOCK.release()


def test_error_page_escapes_html():
    assert "<script>" not in service.error_page("<script>bad</script>")
