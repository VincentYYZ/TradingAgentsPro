"""Run with python -m tradingagents.forecasting; all commands are offline."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import sys
from dataclasses import asdict
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from .adapters import environment_status
from .data import build_dataset
from .runner import RunConfig, backtest, make_models, predict_latest

ROOT = Path(__file__).resolve().parents[2]


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="Offline A-share forecasting research baseline")
    commands = root.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status", help="Inspect dependencies and local checkpoints")
    status.add_argument("--model-root", type=Path, default=ROOT / "model")
    status.add_argument("--kronos-source", type=Path)
    for name in ("inspect", "backtest", "predict"):
        command = commands.add_parser(name)
        command.add_argument("--bars", required=True, type=Path)
        command.add_argument("--calendar", required=True, type=Path,
                             help="CSV with date column, official exchange sessions incl. forecast horizon")
        command.add_argument("--adjustment", required=True, choices=["qfq", "hfq"])
        command.add_argument("--volume-unit", required=True, choices=["shares", "lots"])
        command.add_argument("--factors", type=Path, help="Adjusted close panel: date plus symbol columns")
        command.add_argument("--context", type=int, default=256)
        command.add_argument("--horizon", type=int, default=5)
        command.add_argument("--as-of", help="Use completed bars up to this session")
        if name == "inspect":
            continue
        command.add_argument("--symbols", nargs="+", default=["sh603019"])
        command.add_argument("--models", nargs="+", default=["kronos", "chronos", "lightgbm"])
        command.add_argument("--model-root", type=Path, default=ROOT / "model")
        command.add_argument("--kronos-source", type=Path)
        command.add_argument("--device", default="cpu")
        command.add_argument("--refit-every", type=int, default=20)
        command.add_argument("--min-train", type=int, default=126)
        command.add_argument("--weights", type=json.loads, help="JSON weights keyed by requested models")
        command.add_argument("--output", required=True, type=Path,
                             help="New directory; existing experiments are never overwritten")
        if name == "backtest":
            command.add_argument("--validation-start", required=True)
            command.add_argument("--test-start", required=True)
            command.add_argument("--weight-mode", choices=["equal", "inverse_mse"], default="equal")
            command.add_argument("--cost-bps-per-side", type=float, default=10.0)
    return root


def file_info(path: Path) -> dict:
    with path.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"path": str(path.resolve()), "sha256": checksum, "bytes": path.stat().st_size}


def load_data(args):
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    completed = now.date() if now.time() >= time(15, 10) else now.date() - timedelta(days=1)
    as_of = pd.Timestamp(args.as_of or completed)
    if as_of != as_of.normalize() or as_of > pd.Timestamp(completed):
        raise ValueError("as-of must be a completed date, not a future/intraday bar")
    raw = pd.read_csv(args.bars, dtype={"symbol": str}, parse_dates=["date"])
    raw = raw.loc[raw["date"] <= as_of]
    calendar = pd.read_csv(args.calendar, parse_dates=["date"])["date"]
    factors = None
    audit = {"bars": file_info(args.bars), "calendar": file_info(args.calendar),
             "as_of": str(as_of.date()), "adjustment": args.adjustment,
             "input_volume_unit": args.volume_unit, "amount_unit": "CNY",
             "preprocessing_version": "causal-daily-v1"}
    if args.factors:
        factors = pd.read_csv(args.factors, index_col="date", parse_dates=True)
        factors = factors.loc[factors.index <= as_of]
        audit["factors"] = file_info(args.factors)
    dataset = build_dataset(
        raw, calendar, adjustment=args.adjustment, volume_unit=args.volume_unit,
        context=args.context, horizon=args.horizon, factors=factors,
    )
    return dataset, audit


def dataset_info(dataset) -> dict:
    return {
        "context": dataset.context, "horizon": dataset.horizon,
        "feature_count": len(dataset.features.columns),
        "feature_rows": len(dataset.features), "labeled_rows": len(dataset.labels),
        "symbols": {
            symbol: {
                "observed_bars": int(history["close"].notna().sum()),
                "first": str(history["close"].first_valid_index().date()),
                "last": str(history["close"].last_valid_index().date()),
            } for symbol, history in dataset.histories.items()
        },
    }


def render_report(summary: dict) -> str:
    lines = [
        "# A-Share Forecasting Research Baseline", "",
        "Target: five-session log return by default; see summary.json for exact configuration.",
        "No foundation-model fine-tuning, orders or calibrated up probabilities.", "",
    ]
    for split, models in summary.get("metrics", {}).items():
        lines += [f"## {split.title()}", "",
                  "| Model | Samples | Log-Return RMSE | Log-Return MAE | Direction Accuracy |",
                  "| --- | ---: | ---: | ---: | ---: |"]
        for name, metrics in sorted(models.items()):
            direction = metrics["direction_accuracy"]
            accuracy = f"{direction:.2%}" if direction is not None else "N/A (no direction)"
            lines.append(
                f"| {name} | {metrics['n']} | {metrics['rmse_log_return']:.6f} | "
                f"{metrics['mae_log_return']:.6f} | {accuracy} |"
            )
        if "ensemble" in models and "zero" in models:
            better = models["ensemble"]["rmse_log_return"] < models["zero"]["rmse_log_return"]
            lines += ["", "Ensemble RMSE is " + ("lower" if better else "not lower") +
                      " than the zero-return baseline in this partition."]
        lines.append("")
    quality = summary.get("predictions_with_quality_warnings", {})
    if any(quality.values()):
        lines += ["## Output Quality", "",
                  "Raw generated candle values are preserved, not silently repaired."]
        lines += [f"- {name}: {count} forecasts with quality warnings."
                  for name, count in sorted(quality.items()) if count]
        lines.append("")
    lines += ["## Limitations", ""]
    lines += ["- " + item for item in summary.get("limitations", [])]
    lines += ["", "Full input hashes, checkpoint versions, parameters, intervals, IC and "
              "execution assumptions are stored in summary.json and predictions.jsonl.", ""]
    return "\n".join(lines)


def save(output: Path, forecasts: pd.DataFrame, summary: dict, dataset,
         trades: pd.DataFrame | None = None) -> None:
    output.mkdir(parents=True, exist_ok=False)
    with (output / "predictions.jsonl").open("w", encoding="utf-8") as stream:
        for record in forecasts.to_dict("records"):
            stream.write(json.dumps(record, allow_nan=False) + "\n")
    flat = forecasts.copy()
    for key in ("price_path", "quantiles", "ohlcv_path", "warnings"):
        flat[key] = flat[key].map(json.dumps)
    flat.to_csv(output / "predictions.csv", index=False)
    dataset.features.to_csv(output / "features.csv")
    dataset.labels.to_csv(output / "labels.csv")
    if trades is not None:
        trades.to_csv(output / "execution_scenario.csv", index=False)
    (output / "summary.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False), encoding="utf-8",
    )
    (output / "summary.md").write_text(render_report(summary), encoding="utf-8")


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    try:
        if args.command == "status":
            print(json.dumps(environment_status(args.model_root, args.kronos_source), indent=2))
            return 0
        dataset, audit = load_data(args)
        info = dataset_info(dataset)
        if args.command == "inspect":
            print(json.dumps({"dataset": info, "audit": audit}, indent=2))
            return 0
        if args.output.exists():
            raise ValueError(f"Output exists; choose a new experiment directory: {args.output}")
        config = RunConfig(
            tuple(args.models), tuple(args.symbols), args.refit_every, args.min_train,
            getattr(args, "cost_bps_per_side", 10.0),
        )
        models = make_models(config, args.model_root.resolve(), args.kronos_source, args.device)
        packages = {}
        for name in ("numpy", "pandas", "lightgbm", "torch", "chronos-forecasting", "transformers"):
            try:
                packages[name] = importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError:
                packages[name] = None
        summary = {
            "created_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
            "config": asdict(config), "dataset": info, "audit": audit,
            "python": sys.version, "packages": packages, "device": args.device,
            "kronos_source": str(args.kronos_source) if args.kronos_source else None,
        }
        if args.command == "backtest":
            forecasts, trades, report = backtest(
                dataset, models, config, args.validation_start, args.test_start,
                weight_mode=args.weight_mode, weights=args.weights,
            )
            summary.update(report)
        else:
            forecasts = pd.DataFrame(predict_latest(dataset, models, config, args.weights))
            trades = None
            summary["weights"] = args.weights or {m: 1 / len(config.models) for m in config.models}
            summary["limitations"] = [
                "Adjusted-price forecasts, not guaranteed tradable raw prices.",
                "Pretrained data cutoffs unknown; no calibrated up probability.",
                "EXAONE Finance and stacking are not enabled.",
            ]
        save(args.output, forecasts, summary, dataset, trades)
        print(json.dumps({"output": str(args.output.resolve()), "prediction_rows": len(forecasts),
                          "weights": summary["weights"]}, indent=2))
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, ImportError) as exc:
        print(f"Forecasting error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
