"""Rolling supervised fits and fixed-weight pretrained/tabular comparison."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from .adapters import ChronosAdapter, KronosAdapter
from .data import Dataset
from .evaluation import comparison, evaluation_rows, execution_scenario, training_rows
from .models import Forecast, TabularModel, ensemble

PRIMARY_MODELS = ("kronos", "chronos", "lightgbm")
BASELINES = ("zero", "historical_mean", "ridge")


@dataclass(frozen=True)
class RunConfig:
    models: tuple[str, ...] = PRIMARY_MODELS
    symbols: tuple[str, ...] = ("sh603019",)
    refit_every: int = 20
    min_train: int = 126
    cost_bps_per_side: float = 10.0

    def __post_init__(self):
        allowed = {*PRIMARY_MODELS, *BASELINES}
        if (not self.models or len(set(self.models)) != len(self.models)
                or set(self.models) - allowed):
            raise ValueError(f"Choose unique models from {sorted(allowed)}")
        if not self.symbols or len(set(self.symbols)) != len(self.symbols):
            raise ValueError("Choose nonempty unique symbols")
        if self.refit_every < 1 or self.min_train < 2:
            raise ValueError("refit_every >=1 and min_train >=2 required")
        if not np.isfinite(self.cost_bps_per_side) or not 0 <= self.cost_bps_per_side < 10000:
            raise ValueError("Invalid cost_bps_per_side")


def make_models(config: RunConfig, model_root: Path, kronos_source: Path | None,
                device: str) -> dict:
    result = {}
    for name in dict.fromkeys([*config.models, *BASELINES]):
        if name == "kronos":
            result[name] = KronosAdapter(model_root, kronos_source, device)
        elif name == "chronos":
            result[name] = ChronosAdapter(model_root, device)
        else:
            result[name] = TabularModel(name)
    return result


def fit_supervised(dataset: Dataset, models: dict, config: RunConfig, cutoff) -> None:
    train = training_rows(dataset, cutoff, list(config.symbols))
    if len(train) < config.min_train:
        raise ValueError(f"Only {len(train)} matured training rows before {cutoff}; "
                         f"need {config.min_train}")
    x, y = dataset.features.loc[train.index], train["actual_return"]
    for model in models.values():
        if isinstance(model, TabularModel):
            model.fit(x, y, train["target_date"].max())


def rolling_partition(dataset: Dataset, models: dict, config: RunConfig,
                      start, stop, split: str) -> list[dict]:
    rows = evaluation_rows(dataset, start, stop, list(config.symbols))
    if rows.empty:
        raise ValueError(f"No eligible {split} samples; check history, gaps and split dates")
    missing = set(config.symbols) - set(rows.index.get_level_values("symbol"))
    if missing:
        raise ValueError(f"No eligible {split} samples for {sorted(missing)}")
    output = []
    for step, (origin, group) in enumerate(rows.groupby(level="origin", sort=True)):
        if step % config.refit_every == 0:
            fit_supervised(dataset, models, config, origin)
        for (_, symbol), label in group.iterrows():
            history, future = dataset.window(symbol, origin)
            features = dataset.features.loc[(origin, symbol)]
            for model in models.values():
                prediction = model.predict(symbol, history, future, features)
                output.append({
                    **prediction.to_dict(), "split": split,
                    "actual_return": float(label["actual_return"]),
                })
    return output


def choose_weights(validation: pd.DataFrame, names: tuple[str, ...],
                   mode: str, supplied: dict | None = None) -> dict[str, float]:
    if mode not in ("equal", "inverse_mse"):
        raise ValueError("Weight mode must be equal or inverse_mse")
    if supplied is not None:
        weights = supplied
    elif mode == "equal":
        weights = {name: 1.0 for name in names}
    else:
        weights = {}
        for name in names:
            group = validation.loc[validation["model"] == name]
            if group.empty:
                raise ValueError(f"Missing validation predictions for {name}")
            mse = np.mean((group["actual_return"] - group["predicted_return"]) ** 2)
            weights[name] = 1 / max(float(mse), 1e-12)
    if not isinstance(weights, dict):
        raise ValueError("Weights must be a JSON object keyed by model name")
    values = np.array(list(weights.values()), dtype=float)
    if (set(weights) != set(names) or not np.isfinite(values).all()
            or (values < 0).any() or values.sum() <= 0):
        raise ValueError("Weights must exactly match requested models and be nonnegative")
    normalized = {name: float(value / values.sum()) for name, value in zip(weights, values)}
    return {name: normalized[name] for name in names}


def append_ensembles(records: list[dict], names: tuple[str, ...],
                     weights: dict) -> list[dict]:
    result = list(records)
    fields = set(Forecast.__dataclass_fields__)
    frame = pd.DataFrame(records)
    for (split, origin, symbol), group in frame.groupby(["split", "origin", "symbol"]):
        chosen = group.loc[group["model"].isin(names)].to_dict("records")
        members = [Forecast(**{k: v for k, v in row.items() if k in fields}) for row in chosen]
        prediction = ensemble(members, weights)
        result.append({**prediction.to_dict(), "split": split,
                       "actual_return": float(group["actual_return"].iloc[0])})
    return result


def backtest(dataset: Dataset, models: dict, config: RunConfig, validation_start,
             test_start, *, weight_mode: str = "equal", weights: dict | None = None) -> tuple:
    validation_start, test_start = pd.Timestamp(validation_start), pd.Timestamp(test_start)
    if validation_start >= test_start:
        raise ValueError("validation_start must precede test_start")
    if set(config.symbols) - dataset.histories.keys():
        raise ValueError("Requested symbol absent from dataset")
    validation = rolling_partition(
        dataset, models, config, validation_start, test_start, "validation",
    )
    frozen_weights = choose_weights(pd.DataFrame(validation), config.models, weight_mode, weights)
    # Weights freeze BEFORE any holdout labels are scored. Supervised estimators
    # still refit causally as new labels mature during the prequential holdout.
    test = rolling_partition(dataset, models, config, test_start,
                             dataset.calendar[-1] + pd.Timedelta(days=1), "test")
    forecasts = pd.DataFrame(append_ensembles(validation + test, config.models, frozen_weights))
    metrics = comparison(forecasts)
    quality = {name: int(group["warnings"].map(bool).sum())
               for name, group in forecasts.groupby("model")}
    trades, strategy = execution_scenario(
        forecasts.loc[forecasts["split"] == "test"], dataset, config.cost_bps_per_side,
    )
    return forecasts, trades, {
        "weights": frozen_weights, "weight_mode": "supplied" if weights else weight_mode,
        "predictions_with_quality_warnings": quality,
        "metrics": metrics, "execution_scenario": strategy,
        "method": "expanding supervised fits; strict label_end < refit_origin; no fine-tuning",
        "validation_start": str(validation_start.date()), "test_start": str(test_start.date()),
        "limitations": [
            "Pretrained checkpoints have unknown training-data cutoffs; historical zero-shot "
            "scores are not proof of a strictly unseen market period.",
            "A frozen qfq/hfq snapshot is not a point-in-time corporate-action database.",
            "Validation metrics for fitted weights are selection scores, not final test scores.",
            "Overlapping five-session forecast errors are not independent observations.",
            "Execution scenario assumes next-session open entry and target-session close exit; "
            "ignores price limits, liquidity, slippage, taxes and delistings.",
            "Returns/intervals use adjusted-price units, not guaranteed raw tradable prices.",
            "No calibrated up probability, stacking or EXAONE Finance adapter is enabled.",
            "Raw generated OHLCV may violate candle constraints; flags preserve the original "
            "values rather than silently repairing them. Endpoint-return scores use closes.",
        ],
    }


def predict_latest(dataset: Dataset, models: dict, config: RunConfig,
                   weights: dict | None = None) -> list[dict]:
    origins = [dataset.histories[s]["close"].last_valid_index() for s in config.symbols]
    if any(day is None for day in origins) or len(set(origins)) != 1:
        raise ValueError("All requested symbols must have the same completed origin session")
    origin = origins[0]
    fit_supervised(dataset, models, config, origin)
    normalized = choose_weights(pd.DataFrame(), config.models, "equal", weights)
    output = []
    for symbol in config.symbols:
        history, future = dataset.window(symbol, origin)
        features = dataset.features.loc[(origin, symbol)]
        members = []
        for name, model in models.items():
            prediction = model.predict(symbol, history, future, features)
            output.append(prediction.to_dict())
            if name in config.models:
                members.append(prediction)
        output.append(ensemble(members, normalized).to_dict())
    return output
