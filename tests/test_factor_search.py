from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.factor_search import Spec, design, evaluate, fit, metrics, select, splits
from scripts.factor_search_data import TARGET, parse_rows, validate_panel
from scripts.factor_search_report import render


def synthetic_table(n=440):
    rng = np.random.default_rng(73)
    x = rng.normal(0, 0.02, (n, 2))
    y = 0.8 * x[:, 0] + rng.normal(0, 0.002, n)
    return pd.DataFrame(
        {"y": y, "a": x[:, 0], "b": x[:, 1]},
        index=pd.bdate_range("2023-01-01", periods=n),
    )


@pytest.mark.parametrize("model,alpha", [("ols", 0), ("ridge", 0.001), ("lasso", 0.001)])
def test_estimators_recover_known_relationship(model, alpha):
    frame = synthetic_table()
    b = fit(frame["y"].to_numpy(), frame[["a", "b"]].to_numpy(), model, alpha)
    assert b[1] == pytest.approx(0.8, abs=0.025)
    assert abs(b[2]) < 0.03


def test_lagged_design_is_shifted_before_gaps_are_removed():
    index = pd.bdate_range("2025-01-01", periods=12)
    panel = pd.DataFrame({
        TARGET: np.arange(100, 112, dtype=float),
        "sh000300": np.arange(200, 212, dtype=float),
    }, index=index)
    panel.loc[index[4], TARGET] = np.nan
    table, returns = design(panel, lag=1)
    assert index[4] not in table.index
    assert index[5] not in table.index
    assert table.loc[index[6], "sh000300"] == returns.loc[index[5], "sh000300"]
    assert table.loc[index[6], "y"] == returns.loc[index[6], TARGET]


def test_holdout_mutation_cannot_change_validation_or_winner():
    frame = synthetic_table()
    specs = [Spec(("a",), "ols", 0, 126), Spec(("b",), "ridge", 0.1, 252)]
    original = select(frame, 42, specs)
    mutated = frame.copy()
    mutated.iloc[-42:] = 1000
    after = select(mutated, 42, specs)
    assert original["winner"] == after["winner"]
    pd.testing.assert_frame_equal(original["ranking"], after["ranking"])


def test_evaluation_does_not_fit_on_current_or_future_labels():
    frame = synthetic_table()
    spec = Spec(("a", "b"), "ridge", 0.1, 126)
    before, _, records = evaluate(spec, frame, [(350, 380)], refit_every=10)
    frame.iloc[365:, frame.columns.get_loc("y")] = 20
    after, _, _ = evaluate(spec, frame, [(350, 380)], refit_every=10)
    pd.testing.assert_series_equal(before.iloc[:20], after.iloc[:20])
    for record in records:
        assert record["train_end"] < record["predict_start"]


def test_target_prediction_uses_lag_training_not_same_day_training():
    rng = np.random.default_rng(76)
    x = rng.normal(size=500)
    y = 0.7 * np.roll(x, 1)
    b = fit(y[1:400], x[:399, None], "ols", 0)
    same_day = fit(y[1:400], x[1:400, None], "ols", 0)
    assert b[1] == pytest.approx(0.7)
    assert abs(same_day[1]) < 0.1
    pred = b[0] + x[399:499] * b[1]
    assert metrics(y[400:500], pred)["skill_vs_zero"] > 0.99


def test_no_raw_fallback_for_empty_qfq():
    with pytest.raises(ValueError, match="unadjusted fallback"):
        parse_rows({"data": {"sh123456": {"qfqday": [], "day": [["2025-01-01", 1]]}}},
                   "sh123456")


def test_zero_return_baseline_has_no_claimed_direction_accuracy():
    m = metrics(np.array([0.01, -0.02]), np.zeros(2))
    assert m["skill_vs_zero"] == 0
    assert m["direction_pct"] is None
    assert m["direction_coverage_pct"] == 0


def test_calendar_validation_rejects_bad_prices_and_does_not_fill():
    index = pd.bdate_range("2025-01-01", periods=4)
    frame = pd.DataFrame({TARGET: [100, np.nan, 102, 103],
                          "sh000300": [10, 11, 12, 13]}, index=index)
    assert pd.isna(validate_panel(frame).iloc[1][TARGET])
    frame.iloc[0, 0] = 0
    with pytest.raises(ValueError, match="positive"):
        validate_panel(frame)


def test_split_minimum_and_training_boundary():
    blocks, boundary = splits(500, 63)
    assert blocks[-1][1] == boundary == 437
    assert all(stop - start == 42 for start, stop in blocks)
    with pytest.raises(ValueError):
        splits(200, 63)


def test_duplicate_columns_constant_factor_and_empty_data():
    frame = synthetic_table()
    x = np.column_stack([frame["a"], frame["a"], np.ones(len(frame))])
    b = fit(frame["y"].to_numpy(), x, "ols", 0)
    assert np.isfinite(b).all()
    with pytest.raises(ValueError, match="nonempty"):
        fit(np.array([]), np.zeros((0, 1)), "ols", 0)
