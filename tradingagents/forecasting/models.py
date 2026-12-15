"""Common log-return output and causal supervised baselines."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from scripts.factor_search import fit as fit_linear


@dataclass
class Forecast:
    symbol: str
    origin: str
    target_date: str
    horizon: int
    model: str
    model_version: str
    train_cutoff: str | None
    anchor_close: float
    predicted_return: float
    price_path: list[float] = field(default_factory=list)
    quantiles: dict[str, float] = field(default_factory=dict)
    ohlcv_path: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def __post_init__(self):
        if (self.horizon < 1 or pd.Timestamp(self.target_date) <= pd.Timestamp(self.origin)
                or (self.train_cutoff and pd.Timestamp(self.train_cutoff) > pd.Timestamp(self.origin))):
            raise ValueError("Invalid forecast dates, horizon or training cutoff")
        if not np.isfinite([self.anchor_close, self.predicted_return]).all() or self.anchor_close <= 0:
            raise ValueError("Forecast anchor/return must be finite; anchor must be positive")
        if self.price_path and (len(self.price_path) != self.horizon
                                or not np.isfinite(self.price_path).all()
                                or min(self.price_path) <= 0):
            raise ValueError("Price path must contain horizon positive finite closes")
        if self.price_path and not np.isclose(
                np.log(self.price_path[-1] / self.anchor_close), self.predicted_return,
                atol=1e-8, rtol=1e-6):
            raise ValueError("Terminal price and predicted log return disagree")
        if self.quantiles:
            values = [self.quantiles[q] for q in ("0.1", "0.5", "0.9")]
            if not np.isfinite(values).all() or not values[0] <= values[1] <= values[2]:
                raise ValueError("Invalid/crossing log-return quantiles")
        if not np.isfinite(self.predicted_price) or self.predicted_price <= 0:
            raise ValueError("Invalid predicted price")

    @property
    def predicted_price(self) -> float:
        with np.errstate(over="ignore", under="ignore"):
            return float(self.anchor_close * np.exp(self.predicted_return))

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "predicted_price": self.predicted_price,
                "return_type": "log", "up_probability": None}


def price_forecast(symbol: str, history: pd.DataFrame, future: pd.DatetimeIndex,
                   prices, model: str, version: str, *,
                   quantile_prices: dict | None = None, ohlcv_path=None,
                   warnings: list[str] | None = None) -> Forecast:
    prices = np.asarray(prices, dtype=float)
    if prices.shape != (len(future),) or not np.isfinite(prices).all() or (prices <= 0).any():
        raise ValueError(f"{model}: invalid predicted close path")
    anchor = float(history["close"].iloc[-1])
    quantiles = {}
    if quantile_prices is not None:
        for key in ("0.1", "0.5", "0.9"):
            path = np.asarray(quantile_prices[key], dtype=float)
            if path.shape != prices.shape or not np.isfinite(path).all() or (path <= 0).any():
                raise ValueError(f"{model}: invalid quantile prices")
            quantiles[key] = float(np.log(path[-1] / anchor))
    return Forecast(
        symbol, str(history.index[-1].date()), str(future[-1].date()), len(future),
        model, version, None, anchor, float(np.log(prices[-1] / anchor)),
        prices.tolist(), quantiles, ohlcv_path or [], warnings or [],
    )


class TabularModel:
    """Train-only imputation/scaling; fixed hyperparameters, no holdout tuning."""

    def __init__(self, name: str):
        if name not in ("lightgbm", "ridge", "historical_mean", "zero"):
            raise ValueError(f"Unknown tabular model: {name}")
        self.name = name
        self.version = "baseline-v1"

    def fit(self, x: pd.DataFrame, y: pd.Series, cutoff) -> None:
        if not len(x) or not x.index.equals(y.index) or not np.isfinite(y).all():
            raise ValueError("Nonempty aligned finite training labels required")
        self.cutoff = str(pd.Timestamp(cutoff).date())
        self.columns = list(x.columns)
        self.medians = x.median().fillna(0.0)
        values = x.fillna(self.medians).to_numpy(dtype=float)
        self.mean = float(y.mean())
        if self.name == "ridge":
            self.coefficients = fit_linear(y.to_numpy(), values, "ridge", 0.1)
        elif self.name == "lightgbm":
            try:
                import lightgbm
            except ImportError as exc:
                raise RuntimeError("LightGBM unavailable; install requirements-forecast.txt") from exc
            self.version = f"lightgbm-{lightgbm.__version__}:baseline-v1"
            self.estimator = lightgbm.LGBMRegressor(
                objective="regression", n_estimators=200, learning_rate=0.03,
                num_leaves=15, max_depth=-1, min_child_samples=30,
                reg_lambda=1.0, random_state=42, n_jobs=4, verbosity=-1,
                deterministic=True, force_col_wise=True,
            )
            self.estimator.fit(x.fillna(self.medians), y)

    def predict(self, symbol: str, history: pd.DataFrame, future: pd.DatetimeIndex,
                features: pd.Series) -> Forecast:
        x = features.reindex(self.columns).fillna(self.medians).to_numpy(dtype=float)
        if not np.isfinite(x).all():
            raise ValueError("Nonfinite prediction features")
        if self.name == "ridge":
            predicted = self.coefficients[0] + x @ self.coefficients[1:]
        elif self.name == "lightgbm":
            predicted = self.estimator.predict(pd.DataFrame([x], columns=self.columns))[0]
        else:
            predicted = self.mean if self.name == "historical_mean" else 0.0
        return Forecast(
            symbol, str(history.index[-1].date()), str(future[-1].date()), len(future),
            self.name, self.version, self.cutoff, float(history["close"].iloc[-1]),
            float(predicted),
        )


def ensemble(forecasts: list[Forecast], weights: dict[str, float]) -> Forecast:
    """A point estimate, not a mixture distribution or calibrated probability."""
    if not forecasts or len({f.model for f in forecasts}) != len(forecasts):
        raise ValueError("Require unique nonempty ensemble members")
    members = {f.model: f for f in forecasts}
    if not isinstance(weights, dict) or set(weights) != set(members):
        raise ValueError("Weights must exactly match members; no silent model fallback")
    values = np.array(list(weights.values()), dtype=float)
    if not np.isfinite(values).all() or (values < 0).any() or values.sum() <= 0:
        raise ValueError("Weights must be finite, nonnegative and have positive sum")
    first = forecasts[0]
    keys = ("symbol", "origin", "target_date", "horizon", "anchor_close")
    if any(any(getattr(f, k) != getattr(first, k) for k in keys) for f in forecasts):
        raise ValueError("Ensemble members must share symbol, origin, horizon and anchor")
    normalized = {k: float(v / values.sum()) for k, v in zip(weights, values)}
    result = sum(normalized[k] * members[k].predicted_return for k in normalized)
    cutoff = max((f.train_cutoff for f in forecasts if f.train_cutoff), default=None)
    version = "fixed-v1:" + ",".join(f"{k}={v:.8g}" for k, v in sorted(normalized.items()))
    warnings = [f"{f.model}:{warning}" for f in forecasts for warning in f.warnings]
    return Forecast(first.symbol, first.origin, first.target_date, first.horizon,
                    "ensemble", version, cutoff, first.anchor_close, float(result),
                    warnings=warnings)
