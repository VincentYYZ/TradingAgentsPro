import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tradingagents.forecasting.__main__ import main
from tradingagents.forecasting.adapters import (
    ChronosAdapter, KronosAdapter, environment_status, load_kronos_source, ohlcv_records,
)
from tradingagents.forecasting.data import BAR_COLUMNS, build_dataset, normalize_bars, validate_calendar
from tradingagents.forecasting.collect import result_frame
from tradingagents.forecasting.evaluation import comparison, execution_scenario, score, training_rows
from tradingagents.forecasting.models import Forecast, TabularModel, ensemble, price_forecast
from tradingagents.forecasting.runner import RunConfig, backtest, choose_weights, predict_latest


def sample(n=260, symbols=("sh603019", "sh688041", "sh688256")):
    rng = np.random.default_rng(71)
    calendar = pd.bdate_range("2021-01-04", periods=n + 5)
    frames = []
    for symbol in symbols:
        close = 50 * np.exp(np.cumsum(rng.normal(0.0003, 0.015, n)))
        opening = close * np.exp(rng.normal(0, 0.003, n))
        volume = rng.uniform(1e6, 2e6, n)
        frames.append(pd.DataFrame({
            "date": calendar[:n], "symbol": symbol, "open": opening,
            "high": np.maximum(close, opening) * 1.01,
            "low": np.minimum(close, opening) * 0.99, "close": close,
            "volume": volume, "amount": close * volume,
        }))
    return pd.concat(frames, ignore_index=True), calendar


def dataset(raw, calendar):
    return build_dataset(raw, calendar, adjustment="qfq", volume_unit="shares", context=64)


class FakePretrained:
    def __init__(self, name):
        self.name = name

    def predict(self, symbol, history, future, features=None):
        drift = np.log(history["close"] / history["close"].shift(1)).mean()
        path = float(history["close"].iloc[-1]) * np.exp(drift * np.arange(1, len(future) + 1))
        quantiles = {"0.1": path * .95, "0.5": path, "0.9": path * 1.05}
        return price_forecast(
            symbol, history, future, path, self.name, "test-fixture-not-real-model",
            quantile_prices=quantiles if self.name == "chronos" else None,
        )


def fake_models():
    return {name: FakePretrained(name) for name in ("kronos", "chronos")} | {
        name: TabularModel(name) for name in ("zero", "historical_mean", "ridge")
    }


def test_default_context_and_five_exchange_session_log_label():
    raw, calendar = sample(n=300, symbols=("sh603019",))
    data = build_dataset(raw, calendar, adjustment="qfq", volume_unit="shares")
    origin, symbol = data.labels.index[0]
    assert origin == calendar[255]
    label = data.labels.loc[(origin, symbol)]
    assert label["target_date"] == calendar[260]
    history = data.histories[symbol]
    assert label["actual_return"] == pytest.approx(
        np.log(history.loc[calendar[260], "close"] / history.loc[origin, "close"])
    )


@pytest.mark.parametrize("problem", ["raw", "duplicate", "bad_ohlc", "missing_amount", "bad_symbol"])
def test_rejects_ambiguous_or_invalid_bars(problem):
    raw, calendar = sample(symbols=("sh603019",))
    adjustment = "qfq"
    if problem == "raw":
        adjustment = "raw"
    elif problem == "duplicate":
        raw = pd.concat([raw, raw.iloc[:1]])
    elif problem == "bad_ohlc":
        raw.loc[0, "low"] = 10000
    elif problem == "missing_amount":
        raw = raw.drop(columns="amount")
    else:
        raw.loc[0, "symbol"] = "603019"
    with pytest.raises(ValueError):
        normalize_bars(raw, calendar, adjustment, "shares")


def test_volume_conversion_and_no_missing_bar_imputation():
    raw, calendar = sample(symbols=("sh603019",))
    converted = normalize_bars(raw, calendar, "qfq", "lots")
    assert converted["volume"].iloc[0] == raw["volume"].iloc[0] * 100
    raw = raw.loc[raw["date"] != calendar[100]]
    data = dataset(raw, calendar)
    assert pd.isna(data.histories["sh603019"].loc[calendar[100], "close"])
    for index in range(95, 101):
        assert (calendar[index], "sh603019") not in data.labels.index
    with pytest.raises(ValueError, match="missing or suspended"):
        data.window("sh603019", calendar[120])
    assert data.window("sh603019", calendar[164])[0].shape[0] == 64


def test_calendar_is_not_a_weekday_approximation():
    raw, weekdays = sample(symbols=("sh603019",))
    holiday = weekdays[200]
    calendar = weekdays.delete(200)
    raw = raw.loc[raw["date"] != holiday]
    data = dataset(raw, calendar)
    _, future = data.window("sh603019", weekdays[199])
    assert holiday not in future
    assert future[0] == weekdays[201]
    with pytest.raises(ValueError):
        validate_calendar(calendar[::-1])


def test_causal_features_and_factor_closes_do_not_see_future():
    raw, calendar = sample()
    factors = raw.pivot(index="date", columns="symbol", values="close")
    before = build_dataset(raw, calendar, adjustment="hfq", volume_unit="shares",
                           context=64, factors=factors)
    cutoff = calendar[180]
    changed = raw.copy()
    mask = changed["date"] >= cutoff
    changed.loc[mask, ["open", "high", "low", "close"]] *= 3
    changed_factors = factors.copy()
    changed_factors.loc[cutoff:] *= 10
    after = build_dataset(changed, calendar, adjustment="hfq", volume_unit="shares",
                          context=64, factors=changed_factors)
    earlier = before.features.index.get_level_values("origin") < cutoff
    pd.testing.assert_frame_equal(before.features.loc[earlier], after.features.loc[earlier])


def test_purging_uses_label_endpoint_not_just_origin():
    raw, calendar = sample()
    data = dataset(raw, calendar)
    train = training_rows(data, calendar[180], ["sh603019"])
    assert train["target_date"].max() < calendar[180]
    assert train.index.get_level_values("origin").max() == calendar[174]


def test_holdout_changes_cannot_change_validation_predictions_or_frozen_weights():
    raw, calendar = sample()
    config = RunConfig(("kronos", "chronos"), ("sh603019", "sh688041", "sh688256"),
                       refit_every=10, min_train=30)
    before, _, report = backtest(dataset(raw, calendar), fake_models(), config,
                                 calendar[150], calendar[190], weight_mode="inverse_mse")
    changed = raw.copy()
    changed.loc[changed["date"] >= calendar[190], ["open", "high", "low", "close"]] *= 1.8
    after, _, changed_report = backtest(dataset(changed, calendar), fake_models(), config,
                                        calendar[150], calendar[190], weight_mode="inverse_mse")
    pd.testing.assert_frame_equal(before.loc[before["split"] == "validation"],
                                  after.loc[after["split"] == "validation"])
    assert report["weights"] == changed_report["weights"]
    assert before.loc[before["split"] == "validation", "target_date"].max() < str(calendar[190].date())
    supervised = before.loc[before["model"].isin(["ridge", "historical_mean", "zero"])]
    assert (pd.to_datetime(supervised["train_cutoff"]) < pd.to_datetime(supervised["origin"])).all()
    json.dumps(report, allow_nan=False)


def test_ensemble_is_same_horizon_and_does_not_invent_intervals_or_probability():
    raw, calendar = sample(symbols=("sh603019",))
    data = dataset(raw, calendar)
    history, future = data.window("sh603019", calendar[180])
    first = FakePretrained("kronos").predict("sh603019", history, future)
    second = FakePretrained("chronos").predict("sh603019", history, future)
    combined = ensemble([first, second], {"kronos": 1, "chronos": 3})
    assert combined.predicted_return == pytest.approx(first.predicted_return)
    assert not combined.quantiles and combined.to_dict()["up_probability"] is None
    with pytest.raises(ValueError, match="exactly match"):
        ensemble([first], {"kronos": .5, "chronos": .5})
    second.target_date = str(calendar[190].date())
    with pytest.raises(ValueError, match="share"):
        ensemble([first, second], {"kronos": 1, "chronos": 1})


def test_chronos_maps_regular_steps_back_to_real_sessions_without_future_covariates():
    raw, calendar = sample(symbols=("sh603019",))
    data = dataset(raw, calendar)
    history, future = data.window("sh603019", calendar[180])
    calls = []

    def predict_df(context, **kwargs):
        calls.append((context.copy(), kwargs))
        stamps = pd.date_range(context["timestamp"].iloc[-1] + pd.Timedelta(days=1),
                               periods=5, freq="D")
        return pd.DataFrame({"id": "sh603019", "timestamp": stamps,
                             "0.1": 49., "0.5": 50., "0.9": 51.})

    adapter = object.__new__(ChronosAdapter)
    adapter.version = "fixture"
    adapter.pipeline = SimpleNamespace(predict_df=predict_df)
    prediction = adapter.predict("sh603019", history, future)
    context, kwargs = calls[0]
    assert context["timestamp"].diff().dropna().eq(pd.Timedelta(days=1)).all()
    assert set(context) == {"id", "timestamp", "target"} and "future_df" not in kwargs
    assert prediction.target_date == str(future[-1].date())
    assert prediction.quantiles["0.5"] == pytest.approx(np.log(50 / history["close"].iloc[-1]))


def test_missing_kronos_source_fails_without_downloading(tmp_path):
    with pytest.raises(RuntimeError, match="official source"):
        KronosAdapter(tmp_path, None)
    status = environment_status(tmp_path, None)
    assert status["network_access"] is False
    assert status["exaone_finance"]["generic_exaone_is_not_a_substitute"] is True


def test_kronos_absolute_import_does_not_resolve_to_weights_directory(tmp_path, monkeypatch):
    source = tmp_path / "upstream"
    model_dir = source / "model"
    model_dir.mkdir(parents=True)
    (model_dir / "__init__.py").write_text("from model.module import VALUE\n")
    (model_dir / "module.py").write_text("VALUE = 42\n")
    original = SimpleNamespace(marker="existing-model-package")
    monkeypatch.setitem(sys.modules, "model", original)
    before = sys.path[:]
    loaded = load_kronos_source(source)
    assert loaded.VALUE == 42
    assert sys.modules["model"] is original
    assert sys.path == before


def test_generated_ohlcv_violations_are_flagged_without_repairing_prices():
    future = pd.DatetimeIndex(["2021-01-04", "2021-01-05"])
    raw = pd.DataFrame({"open": [10., 10.], "high": [11., 11.], "low": [9., 10.5],
                        "close": [10.5, 10.6], "volume": [100., 100.], "amount": [1000., 1000.]})
    path, warnings = ohlcv_records(raw, future)
    assert path[0]["is_valid_ohlcv"] is True
    assert path[1]["is_valid_ohlcv"] is False
    assert path[1]["low"] == 10.5 and path[1]["open"] == 10.
    assert warnings == ["raw_ohlcv_constraint_violations:1"]


def test_entirely_suspended_symbols_are_not_reported_as_usable_data():
    raw, calendar = sample(symbols=("sh603019",))
    raw["volume"] = 0.
    with pytest.raises(ValueError, match="no actively traded bars"):
        dataset(raw, calendar)


def test_lightgbm_uses_only_supervised_features_and_fixed_training_parameters(monkeypatch):
    calls = {}

    class Estimator:
        def __init__(self, **kwargs):
            calls["parameters"] = kwargs

        def fit(self, x, y):
            calls["x"], calls["y"] = x.copy(), y.copy()

    monkeypatch.setitem(sys.modules, "lightgbm", SimpleNamespace(
        __version__="test-only", LGBMRegressor=Estimator,
    ))
    x = pd.DataFrame({"ret_5": [.01, .02, np.nan], "volume": [1., 2., 3.]})
    y = pd.Series([.02, .03, -.01])
    model = TabularModel("lightgbm")
    model.fit(x, y, "2021-01-01")
    assert list(calls["x"]) == ["ret_5", "volume"]
    assert calls["x"].loc[2, "ret_5"] == pytest.approx(.015)
    assert calls["parameters"]["random_state"] == 42
    assert calls["y"].equals(y)


def test_single_stock_ic_is_not_a_time_series_correlation():
    frame = pd.DataFrame({"origin": ["2021-01-01", "2021-01-02"],
                          "symbol": ["sh603019"] * 2, "actual_return": [.1, -.1],
                          "predicted_return": [.2, -.2], "quantiles": [{}, {}]})
    metrics = score(frame)
    assert metrics["ic"] is None and metrics["rank_ic"] is None
    assert metrics["direction_accuracy"] == 1
    assert metrics["interval_coverage_80"] is None
    frame["predicted_return"] = 0
    assert score(frame)["direction_accuracy"] is None


def test_interval_metrics_and_identical_comparison_samples():
    frame = pd.DataFrame({
        "origin": ["2021-01-01"] * 3, "symbol": ["a", "b", "c"],
        "target_date": ["2021-01-08"] * 3, "actual_return": [-.02, 0., .02],
        "predicted_return": [-.01, 0., .01],
        "quantiles": [{"0.1": -.03, "0.5": 0., "0.9": .03}] * 3,
        "split": "test", "model": "chronos",
    })
    result = score(frame)
    assert result["ic"] == pytest.approx(1.)
    assert result["interval_coverage_80"] == 1.
    unequal = pd.concat([frame, frame.iloc[:1].assign(model="ridge")])
    with pytest.raises(ValueError, match="identical samples"):
        comparison(unequal)


def test_execution_uses_next_open_and_does_not_overlap_positions():
    raw, calendar = sample(symbols=("sh603019",))
    data = dataset(raw, calendar)
    frame = pd.DataFrame({
        "origin": [str(d.date()) for d in calendar[100:111]],
        "target_date": [str(d.date()) for d in calendar[105:116]],
        "predicted_return": .05, "symbol": "sh603019", "model": "ridge",
    })
    trades, metrics = execution_scenario(frame, data, 10)
    assert trades["entry_date"].iloc[0] == str(calendar[101].date())
    assert trades["entry_date"].iloc[1] == str(calendar[106].date())
    first = trades.iloc[0]
    assert first["net_return"] == pytest.approx(first["exit_close"] / first["entry_open"] * .999 / 1.001 - 1)
    assert metrics["ridge:sh603019"]["trades"] == 3


def test_latest_prediction_needs_real_future_sessions_and_same_symbol_origin():
    raw, calendar = sample(symbols=("sh603019",))
    data = dataset(raw, calendar)
    config = RunConfig(("ridge",), ("sh603019",), min_train=30)
    output = predict_latest(data, {"ridge": TabularModel("ridge")}, config)
    assert output[-1]["target_date"] == str(calendar[-1].date())
    no_future = dataset(raw, calendar[:-5])
    with pytest.raises(ValueError, match="future exchange"):
        predict_latest(no_future, {"ridge": TabularModel("ridge")}, config)


def test_cli_ridge_backtest_saves_auditable_outputs_without_model_runtime(tmp_path, capsys):
    raw, calendar = sample(symbols=("sh603019",))
    bars_path, calendar_path = tmp_path / "bars.csv", tmp_path / "sessions.csv"
    raw.to_csv(bars_path, index=False)
    pd.DataFrame({"date": calendar}).to_csv(calendar_path, index=False)
    output = tmp_path / "experiment"
    args = [
        "backtest", "--bars", str(bars_path), "--calendar", str(calendar_path),
        "--adjustment", "qfq", "--volume-unit", "shares", "--context", "64",
        "--models", "ridge", "--min-train", "30", "--validation-start", str(calendar[150].date()),
        "--test-start", str(calendar[190].date()), "--output", str(output),
    ]
    assert main(args) == 0
    report = json.loads((output / "summary.json").read_text())
    assert "Log-Return RMSE" in (output / "summary.md").read_text()
    assert report["weights"] == {"ridge": 1.0}
    assert len(report["audit"]["bars"]["sha256"]) == 64
    predictions = [json.loads(line) for line in (output / "predictions.jsonl").read_text().splitlines()]
    assert {row["model"] for row in predictions} == {"ridge", "zero", "historical_mean", "ensemble"}
    assert main(args) == 2
    assert "Output exists" in capsys.readouterr().err


@pytest.mark.parametrize("weights", [
    {"kronos": -1}, {"kronos": float("nan")}, {"chronos": 1}, {"kronos": 0},
])
def test_invalid_weights_are_rejected(weights):
    with pytest.raises(ValueError):
        choose_weights(pd.DataFrame(), ("kronos",), "equal", weights)


def test_non_object_weights_and_invalid_costs_fail_explicitly():
    with pytest.raises(ValueError, match="JSON object"):
        choose_weights(pd.DataFrame(), ("kronos",), "equal", [1])
    with pytest.raises(ValueError, match="cost"):
        RunConfig(cost_bps_per_side=float("nan"))


def test_collector_propagates_provider_errors_instead_of_using_empty_data():
    failed = SimpleNamespace(error_code="100", error_msg="provider failure")
    with pytest.raises(RuntimeError, match="provider failure"):
        result_frame(failed)


def test_collector_propagates_pagination_errors():
    class FailedPagination:
        error_code, error_msg = "0", ""

        def next(self):
            self.error_code, self.error_msg = "101", "interrupted page"
            return False

    with pytest.raises(RuntimeError, match="pagination"):
        result_frame(FailedPagination())
