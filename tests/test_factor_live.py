import copy
import json
from datetime import datetime
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.factor_live import Dashboard, clean
from scripts.factor_live_model import (
    SHANGHAI, completed_prices, estimate, inspect_quotes, replay,
)
from scripts.factor_search_data import TARGET


@pytest.fixture
def sample(tmp_path):
    rng = np.random.default_rng(37)
    index = pd.bdate_range(end="2026-11-06", periods=440)
    factors = rng.normal(0, .015, (440, 3))
    target = .5 * factors[:, 0] + rng.normal(0, .01, 440)
    panel = pd.DataFrame(100 * np.exp(np.cumsum(
        np.column_stack([target, factors]), axis=0
    )), index=index, columns=[TARGET, "sh688041", "sh512480", "sh000300"])
    results = {
        mode: {"winner": {
            "factors": ["sh688041", "sh512480"], "model": "ridge",
            "alpha": .1, "window": 252,
        }, "holdout_start": str(index[-63].date())}
        for mode in ("nowcast", "forecast")
    }
    summary = {"experiment": {"start": str(index[0].date())}, "results": results}
    quotes = {
        code: {"price": float(panel[code].iloc[-1]),
               "prev_close": float(panel[code].iloc[-2]),
               "time": "20261106161500", "volume": 10}
        for code in panel
    }
    source = tmp_path / "reports" / "seed"
    source.mkdir(parents=True)
    (source / "report.html").write_text("ok")
    (source / "summary.json").write_text(json.dumps(summary))
    panel.to_csv(source / "prices.csv", index_label="date")
    now = datetime(2026, 11, 6, 16, 30, tzinfo=SHANGHAI)
    return panel, summary, quotes, now, source.parent


def test_snapshot_is_offline_and_refresh_reads_all_quotes(sample, tmp_path):
    panel, _, quotes, now, reports = sample
    calls = []

    def fetcher(codes):
        calls.append(codes)
        return quotes

    app = Dashboard(reports, tmp_path / "cache", fetcher, clock=lambda: now)
    initial = app.snapshot()
    assert not calls and len(initial["history"]["points"]) == 63
    result = app.refresh()
    assert calls == [list(panel)]
    assert result["live"]["nowcast"]["train_end"] == "2026-11-05"
    assert result["live"]["forecast"]["train_end"] == "2026-11-06"
    assert result["live"]["refresh_ok"]
    json.dumps(result, allow_nan=False)


def test_actual_target_price_is_not_a_same_day_factor(sample):
    panel, summary, quotes, now, _ = sample
    original = estimate(panel, summary, quotes, now)
    mutated = copy.deepcopy(quotes)
    mutated[TARGET]["price"] *= 1.2
    after = estimate(panel, summary, mutated, now)
    assert after["actual_price"] != original["actual_price"]
    assert after["nowcast"]["price"] == original["nowcast"]["price"]


def test_next_day_forecast_does_not_use_current_quote_returns(sample):
    panel, summary, quotes, now, _ = sample
    original = estimate(panel, summary, quotes, now)
    changed = copy.deepcopy(quotes)
    changed["sh688041"]["price"] *= 1.15
    after = estimate(panel, summary, changed, now)
    assert after["nowcast"]["price"] != original["nowcast"]["price"]
    assert after["forecast"] == original["forecast"]


def test_missing_factor_blocks_nowcast_instead_of_using_zero(sample):
    panel, summary, quotes, now, _ = sample
    quotes.pop("sh688041")
    result = estimate(panel, summary, quotes, now)
    assert result["nowcast"] is None
    assert any("海光信息" in line for line in result["warnings"])


def test_stale_or_mismatched_quote_is_not_used(sample):
    panel, summary, quotes, now, _ = sample
    quotes["sh688041"]["time"] = "20261105161500"
    result = estimate(panel, summary, quotes, now)
    assert result["nowcast"] is None
    active = datetime(2026, 11, 9, 10, 30, tzinfo=SHANGHAI)
    result = estimate(panel, summary, quotes, active)
    assert result["nowcast"] is None and result["forecast"] is None


def test_preopen_weekend_is_labeled_not_live(sample):
    panel, summary, quotes, _, _ = sample
    now = datetime(2026, 11, 8, 12, 0, tzinfo=SHANGHAI)
    result = estimate(panel, summary, quotes, now)
    assert "非连续竞价" in result["market_status"]
    assert "不是今日实时价格" in result["warnings"][0]


def test_today_partial_daily_bar_is_excluded_from_training_and_replay(sample):
    panel, summary, quotes, _, _ = sample
    now = datetime(2026, 11, 6, 11, 0, tzinfo=SHANGHAI)
    for quote in quotes.values():
        quote["time"] = "20261106110000"
    assert completed_prices(panel, now).index[-1] == pd.Timestamp("2026-11-05")
    result = estimate(panel, summary, quotes, now)
    assert result["forecast"]["basis_date"] == "2026-11-05"
    assert replay(panel, summary, now)["end"] == "2026-11-05"


def test_historical_target_mutation_cannot_change_estimate_for_same_date(sample):
    panel, summary, _, now, _ = sample
    baseline = replay(panel, summary, now)
    changed = panel.copy()
    changed.iloc[-1, 0] *= 1.15
    after = replay(changed, summary, now)
    assert baseline["points"][-1]["nowcast"] == after["points"][-1]["nowcast"]
    assert baseline["points"][-1]["forecast"] == after["points"][-1]["forecast"]
    assert baseline["points"][-1]["actual"] != after["points"][-1]["actual"]


def test_repeated_refreshes_are_coalesced(sample, tmp_path):
    _, _, quotes, now, reports = sample
    calls = []

    def fetcher(codes):
        calls.append(codes)
        return quotes

    app = Dashboard(reports, tmp_path / "cache", fetcher, clock=lambda: now)
    app.refresh()
    result = app.refresh(True)
    assert len(calls) == 1 and result["throttled"]


def test_upstream_failure_disables_estimates_and_preserves_timestamp(sample, tmp_path):
    _, _, quotes, now, reports = sample
    app = Dashboard(reports, tmp_path / "cache", lambda _: quotes, clock=lambda: now)
    previous = app.refresh()

    def failed(_):
        raise RuntimeError("unavailable")

    app.quote_fetcher, app.last_attempt = failed, 0
    result = app.refresh()
    assert not result["live"]["refresh_ok"]
    assert result["live"]["nowcast"] is None and result["live"]["forecast"] is None
    assert result["live"]["fetched_at"] == previous["live"]["fetched_at"]
    assert result["history"] == previous["history"]


def test_history_sync_does_not_store_partial_today_and_resyncs_after_close(sample, tmp_path):
    panel, _, quotes, now, reports = sample
    calls = []

    def loader(start, end, cache, **kwargs):
        calls.append(end)
        return panel.loc[:end], {}

    app = Dashboard(reports, tmp_path / "cache", lambda _: quotes, loader,
                    clock=lambda: now)
    app.panel = app.panel.iloc[:-1]
    active = datetime(2026, 11, 6, 11, 0, tzinfo=SHANGHAI)
    app._sync("2026-11-06", active, True)
    assert calls == ["2026-11-05"]
    assert app.panel.index[-1] == pd.Timestamp("2026-11-05")
    app._sync("2026-11-06", active, False)
    assert len(calls) == 1
    app._sync("2026-11-06", now, False)
    assert calls[-1] == "2026-11-06"
    assert app.panel.index[-1] == pd.Timestamp("2026-11-06")


def test_bad_values_are_json_safe_and_invalid(sample):
    _, _, quotes, now, _ = sample
    quotes["sh688041"]["price"] = float("nan")
    rows, valid = inspect_quotes(quotes, list(quotes), now)
    assert "sh688041" not in valid
    json.dumps(clean(rows), allow_nan=False)


def test_routes_and_static_assets_without_network(sample, tmp_path, monkeypatch):
    from scripts import factor_live
    from scripts.factor_model_service import app
    _, _, quotes, now, reports = sample
    state = Dashboard(reports, tmp_path / "cache", lambda _: quotes, clock=lambda: now)
    monkeypatch.setattr(factor_live, "_dashboard", state)
    client = TestClient(app)
    assert client.get("/dashboard").status_code == 200
    for name in ("dashboard.css", "dashboard.js", "chart_rows.js"):
        assert client.get("/dashboard-assets/" + name).status_code == 200
    assert client.get("/api/dashboard").headers["cache-control"] == "no-store"
    result = client.post("/api/dashboard/refresh", json={"sync_history": False})
    assert result.status_code == 200 and result.json()["live"]["refresh_ok"]
    assert client.post("/api/dashboard/refresh", json={"sync_history": []}).status_code == 422
