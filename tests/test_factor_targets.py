import copy
from datetime import datetime
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import factor_live, factor_search, factor_search_data
from scripts.factor_live import Dashboard
from scripts.factor_live_model import SHANGHAI, estimate, replay
from scripts.factor_profiles import PROFILES, SUGON, get_profile
from scripts.factor_search import Spec, candidates, design, select


def make_sample(tmp_path, profile):
    rng = np.random.default_rng(int(profile.target[2:]))
    dates = pd.bdate_range(end="2026-11-06", periods=440)
    peers = list(profile.universe)[:2]
    columns = [profile.target, *peers, "sh000300"]
    panel = pd.DataFrame(
        80 * np.exp(np.cumsum(rng.normal(0, .015, (len(dates), 4)), axis=0)),
        index=dates, columns=columns,
    )
    summary = {"experiment": {"target": profile.target, "start": str(dates[0].date())},
               "results": {
                   mode: {"winner": {"factors": peers, "model": "ridge",
                                     "alpha": .1, "window": 252},
                          "holdout_start": str(dates[-63].date())}
                   for mode in ("nowcast", "forecast")
               }}
    reports = tmp_path / profile.target / "reports"
    source = reports / "same-id"
    source.mkdir(parents=True)
    (source / "summary.json").write_text(json.dumps(summary))
    (source / "report.html").write_text("ok")
    panel.to_csv(source / "prices.csv", index_label="date")
    quotes = {c: {"price": float(panel[c].iloc[-1]),
                  "prev_close": float(panel[c].iloc[-2]),
                  "time": "20261106161500", "volume": 100} for c in panel}
    now = datetime(2026, 11, 6, 16, 30, tzinfo=SHANGHAI)
    return panel, summary, quotes, now, reports


@pytest.mark.parametrize("profile", list(PROFILES.values()), ids=lambda p: p.key)
def test_profiles_never_include_target_and_have_independent_search(profile):
    expected_count = 23 if profile.key == "byd" else 20
    assert len(profile.universe) == expected_count
    assert "sh000300" in profile.universe
    assert profile.target not in profile.universe
    assert all(profile.target not in group for group in profile.groups)
    specs = candidates(list(profile.universe), profile)
    expected_specs = {"byd": 3420, "sugon": 2628, "luxshare": 2646}[profile.key]
    assert len(specs) == expected_specs
    assert all(set(spec.factors) <= set(profile.universe) for spec in specs)
    assert get_profile(profile.key) == get_profile(profile.target[2:]) == profile


@pytest.mark.parametrize("profile", list(PROFILES.values()), ids=lambda p: p.key)
def test_model_and_replay_use_selected_target_without_leakage(tmp_path, profile):
    panel, summary, quotes, now, _ = make_sample(tmp_path, profile)
    table, _ = design(panel, 0, profile.target)
    assert profile.target not in table
    expected = np.log(panel[profile.target] / panel[profile.target].shift(1)).dropna()
    pd.testing.assert_series_equal(table["y"], expected.rename("y"), check_freq=False)
    original = estimate(panel, summary, quotes, now)
    changed = copy.deepcopy(quotes)
    changed[profile.target]["price"] *= 1.25
    after = estimate(panel, summary, changed, now)
    assert original["nowcast"]["price"] == after["nowcast"]["price"]
    assert original["actual_price"] != after["actual_price"]
    assert original["nowcast"]["train_end"] == "2026-11-05"
    assert original["forecast"]["train_end"] == "2026-11-06"
    historical = replay(panel, summary, now)
    assert len(historical["points"]) == 63
    assert historical["points"][-1]["actual"] == pytest.approx(panel[profile.target].iloc[-1])


@pytest.mark.parametrize("profile", list(PROFILES.values())[1:], ids=lambda p: p.key)
def test_new_target_validation_ignores_holdout_and_uses_correct_baselines(tmp_path, monkeypatch, profile):
    panel, _, _, _, _ = make_sample(tmp_path, profile)
    specs = [Spec((profile.peer,), "ols", 0, 126), Spec(("sh000300",), "ridge", .1, 252)]
    monkeypatch.setattr(factor_search, "candidates", lambda factors, profile: specs)
    table, _ = design(panel, 1, profile.target)
    before = select(table, 63, profile=profile)
    changed = table.copy()
    changed.iloc[-63:] = 10
    after = select(changed, 63, profile=profile)
    pd.testing.assert_frame_equal(before["ranking"], after["ranking"])
    result = factor_search.run_mode(panel, 1, 63, profile)
    assert "peer_only" in result["evaluations"] and "haiguang_only" not in result["evaluations"]
    expected = np.log(panel[profile.target] / panel[profile.target].shift(1)).reindex(
        result["predictions"].index)
    np.testing.assert_allclose(result["predictions"]["actual_return"], expected)


def test_target_states_caches_and_refreshes_are_isolated(tmp_path):
    states, calls = {}, {}
    for profile in PROFILES.values():
        _, _, quotes, now, reports = make_sample(tmp_path, profile)
        calls[profile.target] = []

        def fetcher(codes, profile=profile, quotes=quotes):
            calls[profile.target].append(codes)
            return quotes

        states[profile.target] = Dashboard(
            reports, tmp_path / profile.target / "live", fetcher,
            clock=lambda: now, target=profile.target,
        )
    assert len({str(state.cache) for state in states.values()}) == 3
    for target, state in states.items():
        data = state.snapshot()
        assert data["target"]["target"] == target and not calls[target]
        refreshed = state.refresh()
        assert refreshed["target"]["target"] == target
        assert calls[target] == [list(state.panel)]
    for target, state in states.items():
        again = state.refresh()
        assert again["throttled"] and again["target"]["target"] == target
        assert len(calls[target]) == 1


def test_wrong_target_experiment_is_not_reused(tmp_path):
    profile = get_profile("002594")
    _, _, _, now, reports = make_sample(tmp_path, profile)
    with pytest.raises(ValueError, match="不能借用"):
        Dashboard(reports, tmp_path / "cache", clock=lambda: now, target=SUGON.target)


def test_target_api_validates_and_preserves_default(tmp_path, monkeypatch):
    from scripts.factor_model_service import app
    states = {}
    for profile in PROFILES.values():
        _, _, quotes, now, reports = make_sample(tmp_path, profile)
        states[profile.target] = Dashboard(
            reports, tmp_path / profile.target / "cache", lambda _, q=quotes: q,
            clock=lambda: now, target=profile.target,
        )
    monkeypatch.setattr(factor_live, "_dashboard", states[SUGON.target])
    monkeypatch.setattr(factor_live, "_dashboards", {
        c: state for c, state in states.items() if c != SUGON.target
    })
    client = TestClient(app)
    assert len(client.get("/api/dashboard/targets").json()["targets"]) == 3
    assert client.get("/api/dashboard").json()["target"]["target"] == SUGON.target
    for target in states:
        r = client.get("/api/dashboard", params={"target": target})
        assert r.status_code == 200 and r.json()["target"]["target"] == target
        r = client.post("/api/dashboard/refresh", json={"target": target})
        assert r.status_code == 200 and r.json()["target"]["target"] == target
    assert client.get("/api/dashboard?target=invalid").status_code == 422
    assert client.post("/api/dashboard/refresh", json={"target": "invalid"}).status_code == 422
    html = client.get("/dashboard").text
    assert all(profile.name in html for profile in PROFILES.values())


@pytest.mark.parametrize("profile", list(PROFILES.values())[1:], ids=lambda p: p.key)
def test_data_loader_fetches_selected_universe(tmp_path, monkeypatch, profile):
    dates = pd.bdate_range(end="2026-11-06", periods=440)
    called = []

    def fetch(code, start, end):
        called.append(code)
        return pd.Series(np.linspace(20, 30, len(dates)), index=dates, name=code), []

    monkeypatch.setattr(factor_search_data, "fetch_adjusted", fetch)
    panel, audit = factor_search_data.load_panel(
        str(dates[0].date()), "2026-11-06", tmp_path / "prices",
        progress=lambda _: None, profile=profile,
    )
    assert called == [profile.target, *profile.universe]
    assert audit["target"] == profile.target
    assert profile.target in panel and SUGON.target not in panel
