"""Replay saved forecast origins against the exact, checksum-verified snapshot."""

from __future__ import annotations

import csv
import math

from api.services import forecast_dashboard_service as artifacts


def _metrics(record: dict, future: list[dict], actual_price: float | None) -> dict:
    anchor = record["anchor_close"]
    actual_return = math.log(actual_price / anchor) if actual_price is not None else None
    if (actual_return is not None and record.get("actual_return") is not None
            and not math.isclose(actual_return, record["actual_return"], rel_tol=1e-7, abs_tol=1e-9)):
        raise artifacts.ArtifactError("Saved target differs from the snapshot")
    pairs = [(predicted, bar["close"]) for predicted, bar in zip(record.get("price_path", []), future)
             if bar["close"] is not None]
    error = record["predicted_price"] - actual_price if actual_price is not None else None
    return {
        "model": record["model"], "predicted_price": record["predicted_price"],
        "actual_price": actual_price, "predicted_return": record["predicted_return"],
        "actual_return": actual_return, "price_error": error,
        "absolute_percentage_error": abs(error) / actual_price if error is not None else None,
        "path_points": len(pairs),
        "path_rmse": math.sqrt(sum((p - a) ** 2 for p, a in pairs) / len(pairs)) if pairs else None,
        "path_mae": sum(abs(p - a) for p, a in pairs) / len(pairs) if pairs else None,
    }


def replay(experiment: str, symbol: str, origin: str | None = None) -> dict:
    directory, summary = artifacts._summary(experiment)
    if not summary.get("metrics") or symbol not in summary["config"]["symbols"]:
        raise artifacts.ArtifactError("Select a backtest and one of its symbols")
    records = artifacts._records(directory, symbol=symbol)
    nodes = {}
    for row in records:
        node = {"origin": row["origin"], "target_date": row["target_date"], "split": row["split"]}
        if row["origin"] in nodes and nodes[row["origin"]] != node:
            raise artifacts.ArtifactError("Inconsistent saved node")
        nodes[row["origin"]] = node
    if not nodes:
        raise FileNotFoundError("No saved origins")
    origin = origin or max(nodes)
    if origin not in nodes:
        raise FileNotFoundError("No saved prediction at this origin")
    selected = [row for row in records if row["origin"] == origin]
    target = nodes[origin]["target_date"]
    if len({row["model"] for row in selected}) != len(selected):
        raise artifacts.ArtifactError("Duplicate model at a forecast origin")
    if len({row["anchor_close"] for row in selected}) != 1 or selected[0]["anchor_close"] <= 0:
        raise artifacts.ArtifactError("Inconsistent forecast anchor")
    with artifacts._snapshot_file(summary, "calendar").open(encoding="utf-8") as stream:
        sessions = [row["date"] for row in csv.DictReader(stream)]
    if sessions != sorted(set(sessions)) or origin not in sessions:
        raise artifacts.ArtifactError("Invalid exchange-session calendar")
    horizon = summary["dataset"]["horizon"]
    future_dates = [date for date in sessions if date > origin][:horizon]
    if len(future_dates) != horizon or future_dates[-1] != target:
        raise artifacts.ArtifactError("Saved horizon does not match exchange sessions")
    for row in selected:
        cutoff = row.get("train_cutoff")
        if cutoff is not None and cutoff >= origin:
            raise artifacts.ArtifactError("Training label cutoff is not earlier than the origin")
        path = row.get("price_path", [])
        if path and (len(path) != horizon or any(not math.isfinite(p) or p <= 0 for p in path)):
            raise artifacts.ArtifactError("Invalid saved price path")
        if row.get("horizon", horizon) != horizon or row["predicted_price"] <= 0:
            raise artifacts.ArtifactError("Invalid saved horizon or endpoint")
        if path and not math.isclose(path[-1], row["predicted_price"], rel_tol=1e-7, abs_tol=1e-8):
            raise artifacts.ArtifactError("Path endpoint differs from saved predicted price")
        candles = row.get("ohlcv_path", [])
        if candles and [bar["date"] for bar in candles] != future_dates:
            raise artifacts.ArtifactError("Saved candle dates differ from exchange sessions")
    dates = [date for date in sessions if date <= origin][-60:] + future_dates
    bars = artifacts.snapshot_bars(summary, symbol, dates)
    history = [bar for bar in bars if bar["date"] <= origin]
    future = [bar for bar in bars if bar["date"] > origin]
    if not history or history[-1]["close"] is None or not math.isclose(
        history[-1]["close"], selected[0]["anchor_close"], rel_tol=1e-8, abs_tol=1e-8,
    ):
        raise artifacts.ArtifactError("Saved anchor differs from the historical snapshot")
    return {
        "experiment_id": experiment, "symbol": symbol,
        "nodes": [nodes[date] for date in sorted(nodes)],
        "origin": origin, "target_date": target, "split": nodes[origin]["split"],
        "horizon": horizon, "context": summary["dataset"]["context"],
        "anchor_close": selected[0]["anchor_close"], "records": selected,
        "history": history, "future": future,
        "observed_future": sum(bar["close"] is not None for bar in future),
        "metrics": [_metrics(row, future, future[-1]["close"]) for row in selected],
        "mode": "saved_historical_replay",
    }
