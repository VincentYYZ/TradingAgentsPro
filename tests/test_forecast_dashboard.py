import hashlib
import json
import math
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from api.forecast_routes import router
from api.services import forecast_dashboard_service as service
from api.services import forecast_replay_service


@pytest.fixture
def artifacts(tmp_path, monkeypatch):
    reports, data = tmp_path / "reports", tmp_path / "data"
    reports.mkdir()
    data.mkdir()
    monkeypatch.setattr(service, "REPORTS", reports)
    monkeypatch.setattr(service, "DATA", data)
    dates = ["2025-01-02", "2025-01-03", "2025-01-06", "2025-01-07",
             "2025-01-08", "2025-01-09", "2025-01-10"]
    bars, calendar = data / "bars.csv", data / "calendar.csv"
    bars.write_text("date,symbol,open,high,low,close,volume,amount\n"
                    "2025-01-03,sh603019,10,11,9,10,100,1000\n")
    calendar.write_text("date\n" + "\n".join(dates) + "\n")

    def info(path):
        return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "bytes": path.stat().st_size}

    summary = {
        "created_at": "2025-01-04T10:00:00+08:00",
        "config": {"models": ["ridge"], "symbols": ["sh603019"]},
        "dataset": {"context": 256, "horizon": 5, "symbols": {
            "sh603019": {"observed_bars": 1, "first": dates[1], "last": dates[1]},
        }},
        "audit": {"bars": info(bars), "calendar": info(calendar)},
        "weights": {"ridge": 1}, "metrics": {"test": {"ridge": {"n": 1}}},
    }
    record = {
        "symbol": "sh603019", "origin": dates[1], "target_date": dates[-1],
        "model": "ridge", "anchor_close": 10., "predicted_return": .01,
        "predicted_price": 10.1, "actual_return": .02, "split": "test",
    }
    for name, backtest in (("backtest", True), ("latest", False)):
        directory = reports / name
        directory.mkdir()
        value = json.loads(json.dumps(summary))
        if not backtest:
            value.pop("metrics")
        (directory / "summary.json").write_text(json.dumps(value))
        (directory / "predictions.jsonl").write_text(json.dumps(record) + "\n")
    return reports, data, summary, record


def test_dashboard_selects_real_matching_snapshot_and_preserves_gaps(artifacts):
    result = service.dashboard()
    assert result["experiment"]["id"] == "backtest"
    assert result["latest"]["experiment_id"] == "latest"
    assert result["latest"]["future_sessions"][0] == "2025-01-06"
    assert result["history"][0]["close"] is None
    assert result["history"][1]["close"] == 10
    assert result["summary"]["audit"]["bars"]["path"] == "bars.csv"
    assert result["mode"] == "read_only_artifacts"
    json.dumps(result, allow_nan=False)


def test_incompatible_predictions_are_never_mixed(artifacts):
    reports, _, summary, _ = artifacts
    summary.pop("metrics")
    summary["config"]["models"] = ["lightgbm"]
    (reports / "latest" / "summary.json").write_text(json.dumps(summary))
    assert service.dashboard()["latest"] is None


def test_corrupt_and_incomplete_runs_do_not_hide_completed_experiments(artifacts):
    reports, _, _, _ = artifacts
    (reports / "partial").mkdir()
    catalog = service.experiments()
    assert len(catalog["experiments"]) == 2
    assert len(catalog["warnings"]) == 1


def test_snapshot_tampering_is_rejected(artifacts):
    _, data, _, _ = artifacts
    with (data / "bars.csv").open("a") as stream:
        stream.write("tampered")
    with pytest.raises(service.ArtifactError, match="verification"):
        service.dashboard()


def test_snapshot_cannot_reference_outside_the_allowed_data_root(artifacts, tmp_path):
    reports, _, summary, _ = artifacts
    outside = tmp_path / "outside.csv"
    outside.write_text("private")
    summary["audit"]["bars"] = {
        "path": str(outside), "sha256": hashlib.sha256(outside.read_bytes()).hexdigest(),
    }
    (reports / "backtest" / "summary.json").write_text(json.dumps(summary))
    with pytest.raises(service.ArtifactError, match="verification"):
        service.dashboard()


def test_paths_unknown_symbols_and_partitions_are_rejected(artifacts):
    for kwargs in ({"experiment": "../outside"}, {"symbol": "sh688041"}, {"split": "train"}):
        with pytest.raises(service.ArtifactError):
            service.dashboard(**kwargs)


def test_read_only_routes_report_empty_and_invalid_state(artifacts, monkeypatch, tmp_path):
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    assert client.get("/v1/forecasting/dashboard").status_code == 200
    assert client.get("/v1/forecasting/dashboard?split=train").status_code == 422
    assert client.post("/v1/forecasting/dashboard").status_code == 405
    monkeypatch.setattr(service, "REPORTS", tmp_path / "empty")
    assert client.get("/v1/forecasting/dashboard").status_code == 404


def test_main_app_mount_is_authenticated():
    from api.main import app

    client = TestClient(app)
    assert client.get("/v1/forecasting/experiments").status_code == 401
    assert client.get("/v1/forecasting/dashboard").status_code == 401
    assert client.get("/v1/forecasting/replay?experiment=backtest&symbol=sh603019").status_code == 401


@pytest.fixture
def replay_artifacts(artifacts):
    reports, data, summary, record = artifacts
    bars = data / "bars.csv"
    with bars.open("a") as stream:
        for date, close in zip(
            ["2025-01-06", "2025-01-07", "2025-01-08", "2025-01-09", "2025-01-10"],
            [10.2, 10.4, 10.6, 10.8, 11.0],
        ):
            stream.write(f"{date},sh603019,{close},{close},{close},{close},100,1000\n")
    summary["audit"]["bars"]["sha256"] = hashlib.sha256(bars.read_bytes()).hexdigest()
    summary["audit"]["bars"]["bytes"] = bars.stat().st_size
    record.update(horizon=5, train_cutoff="2025-01-02", predicted_price=10.5,
                  predicted_return=math.log(1.05), actual_return=math.log(1.1), price_path=[])
    path_record = {**record, "model": "kronos", "train_cutoff": None,
                   "price_path": [10.1, 10.2, 10.3, 10.4, 10.5]}
    summary["config"]["models"] = ["kronos", "ridge"]
    summary["weights"] = {"kronos": .5, "ridge": .5}
    (reports / "backtest" / "summary.json").write_text(json.dumps(summary))
    (reports / "backtest" / "predictions.jsonl").write_text(
        json.dumps(record) + "\n" + json.dumps(path_record) + "\n")
    return reports, data, summary, record, path_record


def test_replay_aligns_saved_paths_and_real_prices_on_exchange_sessions(replay_artifacts):
    result = forecast_replay_service.replay("backtest", "sh603019")
    assert result["origin"] == "2025-01-03"
    assert result["target_date"] == "2025-01-10"
    assert result["future"][0]["date"] == "2025-01-06"
    assert result["observed_future"] == 5
    assert result["history"][-1]["date"] == result["origin"]
    assert all(row["date"] <= result["origin"] for row in result["history"])
    by_model = {row["model"]: row for row in result["metrics"]}
    assert by_model["ridge"]["price_error"] == pytest.approx(-.5)
    assert by_model["ridge"]["absolute_percentage_error"] == pytest.approx(.5 / 11)
    assert by_model["ridge"]["path_rmse"] is None
    assert by_model["kronos"]["path_points"] == 5
    assert by_model["kronos"]["path_rmse"] == pytest.approx(math.sqrt(.11))
    assert by_model["kronos"]["path_mae"] == pytest.approx(.3)
    assert by_model["ridge"]["actual_return"] == pytest.approx(math.log(1.1))


def test_replay_does_not_choose_a_nearby_date_when_requested_node_is_missing(replay_artifacts):
    with pytest.raises(FileNotFoundError):
        forecast_replay_service.replay("backtest", "sh603019", "2025-01-07")


def test_replay_preserves_missing_future_prices_and_excludes_them_from_path_error(replay_artifacts):
    reports, data, summary, _, _ = replay_artifacts
    bars = data / "bars.csv"
    bars.write_text("\n".join(line for line in bars.read_text().splitlines()
                              if not line.startswith(("2025-01-08", "2025-01-10"))) + "\n")
    summary["audit"]["bars"]["sha256"] = hashlib.sha256(bars.read_bytes()).hexdigest()
    (reports / "backtest" / "summary.json").write_text(json.dumps(summary))
    result = forecast_replay_service.replay("backtest", "sh603019")
    assert result["future"][2]["close"] is None
    assert result["future"][-1]["close"] is None
    assert result["observed_future"] == 3
    for metric in result["metrics"]:
        assert metric["actual_price"] is None
        assert metric["price_error"] is None
        assert metric["absolute_percentage_error"] is None
    kronos = next(row for row in result["metrics"] if row["model"] == "kronos")
    assert kronos["path_points"] == 3
    assert kronos["path_rmse"] == pytest.approx(math.sqrt((.01 + .04 + .16) / 3))


@pytest.mark.parametrize("change", [
    {"train_cutoff": "2025-01-03"},
    {"price_path": [10.1]},
    {"target_date": "2025-01-09"},
    {"anchor_close": 12},
    {"actual_return": .8},
])
def test_replay_rejects_leakage_or_misaligned_saved_forecasts(replay_artifacts, change):
    reports, _, _, record, _ = replay_artifacts
    (reports / "backtest" / "predictions.jsonl").write_text(json.dumps({**record, **change}) + "\n")
    with pytest.raises(service.ArtifactError):
        forecast_replay_service.replay("backtest", "sh603019")


def test_replay_rejects_tampered_snapshot(replay_artifacts):
    _, data, _, _, _ = replay_artifacts
    with (data / "bars.csv").open("a") as stream:
        stream.write("corrupt")
    with pytest.raises(service.ArtifactError):
        forecast_replay_service.replay("backtest", "sh603019")


def test_replay_api_validates_dates_and_distinguishes_missing_nodes(replay_artifacts):
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    url = "/v1/forecasting/replay?experiment=backtest&symbol=sh603019"
    assert client.get(url).json()["mode"] == "saved_historical_replay"
    assert client.get(url + "&origin=2025-01-07").status_code == 404
    assert client.get(url + "&origin=2025-99-99").status_code == 422
    assert client.post(url).status_code == 405
