"""Purged sample selection, endpoint metrics and an explicit execution scenario."""

from __future__ import annotations

import numpy as np
import pandas as pd

from .data import Dataset


def training_rows(dataset: Dataset, cutoff, symbols: list[str]) -> pd.DataFrame:
    cutoff = pd.Timestamp(cutoff)
    labels = dataset.labels
    mask = (labels.index.get_level_values("origin") < cutoff) & (
        labels["target_date"] < cutoff
    ) & labels.index.get_level_values("symbol").isin(symbols)
    return labels.loc[mask]


def evaluation_rows(dataset: Dataset, start, stop, symbols: list[str]) -> pd.DataFrame:
    start, stop = pd.Timestamp(start), pd.Timestamp(stop)
    if start >= stop:
        raise ValueError("Evaluation start must precede exclusive stop")
    labels = dataset.labels
    origins = labels.index.get_level_values("origin")
    # Purge labels whose endpoint touches/crosses the next partition.
    return labels.loc[(origins >= start) & (origins < stop)
                      & (labels["target_date"] < stop)
                      & labels.index.get_level_values("symbol").isin(symbols)]


def _correlation(group: pd.DataFrame, rank: bool) -> float:
    if len(group) < 3:
        return np.nan
    x, y = group["predicted_return"], group["actual_return"]
    if rank:
        x, y = x.rank(), y.rank()
    if x.nunique() < 2 or y.nunique() < 2:
        return np.nan
    return float(x.corr(y))


def score(frame: pd.DataFrame) -> dict:
    if frame.empty:
        raise ValueError("Cannot score an empty prediction set")
    y = frame["actual_return"].to_numpy(dtype=float)
    predicted = frame["predicted_return"].to_numpy(dtype=float)
    if not np.isfinite(y).all() or not np.isfinite(predicted).all():
        raise ValueError("Metrics require finite actual/predicted log returns")
    errors = y - predicted
    active = predicted != 0
    ic, rank_ic = [], []
    for _, group in frame.groupby("origin"):
        ic.append(_correlation(group, False))
        rank_ic.append(_correlation(group, True))

    def mean_or_none(values):
        finite = np.array(values, dtype=float)
        finite = finite[np.isfinite(finite)]
        return float(finite.mean()) if len(finite) else None

    result = {
        "n": len(frame), "rmse_log_return": float(np.sqrt(np.mean(errors ** 2))),
        "mae_log_return": float(np.mean(np.abs(errors))),
        "direction_accuracy": (float(np.mean(np.sign(predicted[active]) == np.sign(y[active])))
                               if active.any() else None),
        "direction_coverage": float(active.mean()),
        "ic": mean_or_none(ic), "rank_ic": mean_or_none(rank_ic),
        "ic_dates": int(sum(np.isfinite(ic))), "interval_coverage_80": None,
        "interval_width_log_return": None, "quantile_pinball_loss": None,
    }
    quantiles = frame["quantiles"].tolist() if "quantiles" in frame else []
    if quantiles and all(set(q) >= {"0.1", "0.5", "0.9"} for q in quantiles):
        matrix = np.array([[q[str(level)] for level in (0.1, 0.5, 0.9)] for q in quantiles])
        if not np.isfinite(matrix).all() or (np.diff(matrix, axis=1) < 0).any():
            raise ValueError("Invalid quantiles in evaluation")
        result["interval_coverage_80"] = float(np.mean((matrix[:, 0] <= y) & (y <= matrix[:, 2])))
        result["interval_width_log_return"] = float(np.mean(matrix[:, 2] - matrix[:, 0]))
        residual = y[:, None] - matrix
        levels = np.array([0.1, 0.5, 0.9])
        result["quantile_pinball_loss"] = float(np.mean(np.maximum(
            levels * residual, (levels - 1) * residual,
        )))
    return result


def comparison(frame: pd.DataFrame) -> dict:
    if frame.duplicated(["split", "model", "origin", "symbol"]).any():
        raise ValueError("Duplicate prediction records")
    report = {}
    for split, partition in frame.groupby("split"):
        report[split] = {}
        expected = None
        for model, group in partition.groupby("model"):
            keys = set(zip(group["origin"], group["symbol"], group["target_date"]))
            if expected is not None and keys != expected:
                raise ValueError("Models must be evaluated on identical samples")
            expected = keys
            report[split][model] = score(group)
    return report


def execution_scenario(frame: pd.DataFrame, dataset: Dataset,
                       cost_bps_per_side: float = 10.0) -> tuple[pd.DataFrame, dict]:
    """Long/cash, nonoverlapping trades per symbol; never fill at signal close."""
    if not np.isfinite(cost_bps_per_side) or not 0 <= cost_bps_per_side < 10000:
        raise ValueError("Costs must be finite and in [0, 10000) bps per side")
    cost = cost_bps_per_side / 10000
    trades, metrics = [], {}
    for (model, symbol), group in frame.groupby(["model", "symbol"]):
        last_exit = pd.Timestamp.min
        returns = []
        for row in group.sort_values("origin").itertuples():
            origin, exit_day = pd.Timestamp(row.origin), pd.Timestamp(row.target_date)
            entry_day = dataset.calendar[dataset.calendar.get_loc(origin) + 1]
            if entry_day <= last_exit or row.predicted_return <= 0:
                continue
            history = dataset.histories[symbol]
            entry, exit_price = float(history.loc[entry_day, "open"]), float(history.loc[exit_day, "close"])
            if not np.isfinite([entry, exit_price]).all() or min(entry, exit_price) <= 0:
                raise ValueError("Invalid execution prices")
            net = exit_price / entry * (1 - cost) / (1 + cost) - 1
            returns.append(net)
            trades.append({
                "model": model, "symbol": symbol, "signal_date": row.origin,
                "entry_date": str(entry_day.date()), "exit_date": row.target_date,
                "entry_open": entry, "exit_close": exit_price, "net_return": net,
            })
            last_exit = exit_day
        curve = np.r_[1.0, np.cumprod(1 + np.array(returns))]
        metrics[f"{model}:{symbol}"] = {
            "trades": len(returns), "net_total_return": float(curve[-1] - 1),
            "max_drawdown": float(np.min(curve / np.maximum.accumulate(curve) - 1)),
        }
    return pd.DataFrame(trades, columns=[
        "model", "symbol", "signal_date", "entry_date", "exit_date",
        "entry_open", "exit_close", "net_return",
    ]), metrics
